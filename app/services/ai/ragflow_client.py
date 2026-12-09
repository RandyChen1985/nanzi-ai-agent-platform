import asyncio
from collections import OrderedDict
import json
import logging
import time
from typing import AsyncGenerator, Dict, List, Optional, Sequence, Any
import httpx

from app.core.errors import (
    RagFlowError,
    RagFlowServiceError,
    RagFlowTransientError,
    RagFlowUnavailableError,
)
from app.services.config_service import ConfigService

logger = logging.getLogger(__name__)

# 超时策略
# RAGFlow 的元数据接口在本平台上实测可达 5s+，写操作（删除 / 解析）还要在它
# 内部清理向量库索引，检索更要等 embedding 模型返回；超时给得太紧会把 RAGFlow
# 的真实错误掩盖成客户端超时（对方还在重试，我们已经放弃），排查时只能看到
# 一行空的 ``httpx.ReadTimeout``。
DEFAULT_METADATA_TIMEOUT = 20.0
DEFAULT_WRITE_TIMEOUT = 30.0
DEFAULT_RETRIEVE_TIMEOUT = 30.0

#: 「只问某几个库在不在、有多少文档」这类只做展示的定向查询。
#: 它不该和元数据列表用同一个 20s 超时：审批弹窗卡在这一步，用户看到的
#: 就是转圈几十秒；查不到也不影响主流程，退回本地快照即可。
DEFAULT_DATASET_LOOKUP_TIMEOUT = 3.0

#: RAGFlow 的 ``top_k`` 是「参与向量余弦计算的候选 chunk 数」（官方默认 1024），
#: 不是返回条数；返回条数由 ``page_size`` 控制。把 top_k 当成「前 n 条」会让
#: 召回池被压缩到个位数，阈值过滤后基本凑不满，检索质量明显低于控制台。
RAGFLOW_VECTOR_CANDIDATE_TOP_K = 1024

# 库列表的短缓存：首屏要翻 10+ 页，不加缓存等于每个用户每次进页面都重打一遍；
# 但也不能久，否则刚建的库要等很久才出现。写操作会显式 clear。
DATASET_LIST_TTL = 60.0
_datasets_cache: Dict[str, "tuple[float, List[Dict[str, Any]]]"] = {}
_datasets_cache_locks: Dict[str, asyncio.Lock] = {}


# 文档列表同理：知识库工作区要一次拿全量做内存过滤/排序/分页，不可能每翻一页
# 就重打一遍 RAGFlow（250 个文档 = 3 个请求，翻页时会被放大成几十次）。
# 键是 ``base_url|dataset_id``：不同知识库、不同引擎地址互不干扰。
DOCUMENT_LIST_TTL = 60.0
#: 缓存条目上限。每个库一份全量文档列表（大库几千条），只靠 TTL 惰性过期时，
#: 一个小时内被翻过的库会一直占着内存。超限按 LRU 挤掉最久没访问的。
DOCUMENTS_CACHE_MAX_ENTRIES = 200
_documents_cache: "OrderedDict[str, tuple[float, List[Dict[str, Any]]]]" = OrderedDict()
_documents_cache_locks: Dict[str, asyncio.Lock] = {}


def _remember_documents(key: str, items: List[Dict[str, Any]]) -> None:
    """写入缓存并维持 LRU 上限。

    ``OrderedDict`` 保证「最近读过的排到最后」，超限时从头部淘汰。
    用普通 dict 的话 popitem 淘汰的是最早**写入**的，热门库反而可能被挤掉。
    """
    _documents_cache[key] = (time.monotonic(), [dict(item) for item in items])
    _documents_cache.move_to_end(key)
    while len(_documents_cache) > DOCUMENTS_CACHE_MAX_ENTRIES:
        _documents_cache.popitem(last=False)


def clear_dataset_list_cache() -> None:
    """建库 / 删库 / 同步后调用：否则用户会看到 60 秒前的旧列表。"""
    _datasets_cache.clear()


def clear_document_list_cache(dataset_id: Optional[str] = None) -> None:
    """上传 / 删除 / 改名 / 触发解析后调用，避免列表在 60s 内看不到变化。

    不传 ``dataset_id`` 时清空全部（跨库移动文档之类的场景）。
    """
    if not dataset_id:
        _documents_cache.clear()
        return
    suffix = f"|{dataset_id}"
    for key in [k for k in _documents_cache if k.endswith(suffix)]:
        _documents_cache.pop(key, None)


def clear_write_method_contract_cache() -> None:
    """清掉「文档 / 切片更新用 PUT 还是 PATCH」的探测结果。

    测试之间需要隔离；运维把 RAGFlow 换成另一个发行版（或回滚升级）后，
    也应当调一次，否则会继续按旧的缓存方法发请求。
    """
    RagFlowClient._write_method_cache.clear()


def _wrap_transport_error(
    exc: httpx.TransportError, action: str, timeout_val: float
) -> RagFlowError:
    """把 httpx 的网络层异常翻译成带排查线索的 RagFlowError。

    ``str(httpx.ReadTimeout())`` 是空字符串，所以这里显式带上异常类型，
    并针对超时补上「RAGFlow 很可能在等它依赖的模型服务」这一常见根因。
    """
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return RagFlowTransientError(
            f"RAGFlow {action} 无法连接（{type(exc).__name__}）：{exc!r}。"
            "请确认 RAGFlow 服务地址可达。"
        )
    if isinstance(exc, httpx.TimeoutException):
        return RagFlowUnavailableError(
            f"RAGFlow {action} 超时（{timeout_val:g}s，{type(exc).__name__}）。"
            "RAGFlow 可能正在等待它依赖的服务（向量库 / embedding 模型）返回，"
            "请检查 RAGFlow 的模型提供商配置与连通性。"
        )
    return RagFlowUnavailableError(
        f"RAGFlow {action} 网络异常（{type(exc).__name__}）：{exc!r}。"
    )


class RagFlowClient:
    """
    Client for interacting with RAGFlow OpenAPI.
    Handles authentication, conversation management, and streaming responses.
    """

    def __init__(
        self, 
        config_prefix: str = "ragflow",
        override_url: Optional[str] = None,
        override_key: Optional[str] = None
    ):
        self.base_url: Optional[str] = override_url
        if self.base_url and self.base_url.endswith("/"):
            self.base_url = self.base_url[:-1]
        self.api_key: Optional[str] = override_key
        self.config_prefix: str = config_prefix

    async def _ensure_config(self):
        """Lazy load configuration"""
        if not self.base_url:
            self.base_url = await ConfigService.get(f"{self.config_prefix}_api_url")
            if self.base_url and self.base_url.endswith("/"):
                self.base_url = self.base_url[:-1]
        
        if not self.api_key:
            self.api_key = await ConfigService.get(f"{self.config_prefix}_api_key")
            
        if not self.base_url or not self.api_key:
            raise ValueError(f"RAGFlow configuration ({self.config_prefix}_api_url, {self.config_prefix}_api_key) is missing.")

    def _translate_error(self, error_msg: str, action: str) -> str:
        """Translate raw RAGFlow error messages into friendly Chinese tips"""
        msg = (error_msg or "").strip()
        if "lacks permission for datasets" in msg:
            return "RAGFlow 权限拒绝：当前配置的 API Key 无权操作该知识库。该知识库可能属于其他用户或团队空间，请联系管理员确认授权状态，或直接在 RAGFlow 控制台操作。"
        if "lacks permission for documents" in msg:
            return "RAGFlow 权限拒绝：当前配置的 API Key 无权操作该文档。该文档可能属于其他用户，请确认权限。"
        if "Dataset not found" in msg or "dataset not found" in msg:
            return "RAGFlow 侧未找到该知识库，可能已被物理删除。"
        if "Document not found" in msg or "document not found" in msg:
            return "RAGFlow 侧未找到该文档，可能已被物理删除。"
        if "ModelException" in msg or "Connection error" in msg or "APIConnectionError" in msg:
            return (
                "RAGFlow 的模型服务连接失败：RAGFlow 无法访问它配置的模型提供商"
                "（embedding / LLM）。常见原因是 Base URL 或 API Key 失效、"
                f"模型服务宕机或网络不通。原始错误: {msg}"
            )
        return f"RAGFlow {action} 错误: {msg}"

    def _describe_non_json_response(
        self, response: httpx.Response, action: str, exc: Exception
    ) -> str:
        """把「HTTP 200 但响应体不是 JSON」翻译成可排查的中文错误。

        RAGFlow 正常返回时一定是 JSON。拿到 200 + 空响应 / HTML，通常说明请求
        在链路上被反向代理、API 网关或登录页截走了，此时裸抛
        ``JSONDecodeError: Expecting value: line 1 column 1 (char 0)`` 会让排查
        者误以为是 API Key 或代码问题，因此这里把状态码、Content-Type、URL 和
        响应体片段一并带出来。
        """
        content_type = response.headers.get("content-type") or "未提供"
        raw = response.content or b""
        snippet = " ".join(raw[:300].decode("utf-8", errors="replace").split())

        # httpx 的 Response.request 在未关联请求时会抛 RuntimeError，
        # getattr 也挡不住（属性访问本身就会抛），因此用 try/except 兜底。
        request_url = ""
        try:
            request_url = str(response.request.url)
        except Exception:  # noqa: BLE001 - 仅用于取诊断信息，取不到就留空
            pass

        parts = [
            f"RAGFlow {action} 返回的内容不是 JSON（HTTP {response.status_code}，"
            f"Content-Type: {content_type}"
            + (f"，URL: {request_url}" if request_url else "")
            + "）。"
        ]
        if raw:
            parts.append(f"响应体前 {len(raw[:300])} 字节：{snippet}")
        else:
            parts.append("响应体为空（0 字节）。")
        parts.append(
            "常见原因：请求被反向代理 / API 网关 / 登录页拦截后返回了空响应或 HTML，"
            "或者服务地址指向了非 RAGFlow OpenAPI 的服务。请检查 RAGFlow 服务地址与网络链路。"
        )
        parts.append(f"原始解析错误：{type(exc).__name__}: {exc}")
        return " ".join(parts)

    # --- RAGFlow 版本字段归一化 ---
    # RAGFlow 1.0 起改了一批字段名，这里统一归一化，让上层（前端、同步服务）
    # 不必同时兼容两套字段：
    #   数据集：chunk_method（0.x）→ parser_id（1.0）
    #   文档：  run（0.x）        → ingestion_status（1.0）
    _INGESTION_STATUS_TO_RUN = {
        "UNSTART": "UNSTART",
        "PENDING": "RUNNING",
        "RUNNING": "RUNNING",
        "COMPLETED": "DONE",
        "DONE": "DONE",
        "SUCCESS": "DONE",
        "FAILED": "FAIL",
        "FAIL": "FAIL",
        "ERROR": "FAIL",
        "CANCELED": "UNSTART",
        "CANCELLED": "UNSTART",
    }

    @staticmethod
    def _extract_datasets(data: Any) -> List[Dict[str, Any]]:
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("datasets") or data.get("items") or data.get("data") or []
        return []

    @classmethod
    def _normalize_dataset(cls, dataset: Any) -> Any:
        """为 1.0 的数据集补上 0.x 的 ``chunk_method`` 别名（值取 ``parser_id``）。

        1.0 的列表接口只返回 ``parser_id``，而管理端仍按 ``chunk_method``
        展示解析算法，缺字段会一直显示「未设置」。
        """
        if isinstance(dataset, dict) and not dataset.get("chunk_method"):
            parser_id = dataset.get("parser_id")
            if parser_id:
                dataset["chunk_method"] = parser_id
        return dataset

    @staticmethod
    def _extract_documents(data: Any) -> List[Dict[str, Any]]:
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("docs") or data.get("documents") or data.get("data") or []
        return []

    @classmethod
    def _extract_documents_page(
        cls, data: Any
    ) -> "tuple[List[Dict[str, Any]], Optional[int]]":
        """文档列表的「当页 + 总数」：RAGFlow 把 total 放在 data 里，各版本层级不同。"""
        docs = cls._extract_documents(data)
        total: Optional[int] = None
        if isinstance(data, dict):
            raw_total = data.get("total")
            try:
                total = int(raw_total) if raw_total is not None else None
            except (TypeError, ValueError):
                total = None
        return (docs if isinstance(docs, list) else []), total

    @classmethod
    def _normalize_document(cls, document: Any) -> Any:
        """把 1.0 的字段别名补齐成前端认识的 0.x 契约。

        1.0 不再返回 ``run``，而前端 ``getDocStatus`` 只认 ``run`` / ``status``，
        缺字段会把已解析完成的文档显示成「未解析」，因此补一个等价别名。

        同理，1.0 的列表只回 ``status``（``"1"`` / ``"0"`` 表示启用 / 停用），
        不再回 ``enabled``，而前端 ``isDocEnabled`` 与文档详情页的「参与检索」
        只读 ``enabled`` —— 缺字段会让停用文档显示成「参与检索」。这里只在
        ``enabled`` 缺失时用 ``status`` 补，0.x 已有 ``enabled`` 时以它为准。
        """
        if not isinstance(document, dict):
            return document
        if document.get("run") in (None, ""):
            status = str(document.get("ingestion_status") or "").upper()
            mapped = cls._INGESTION_STATUS_TO_RUN.get(status)
            if mapped:
                document["run"] = mapped
        if document.get("enabled") in (None, ""):
            raw_status = document.get("status")
            if raw_status not in (None, ""):
                document["enabled"] = (
                    1 if str(raw_status).strip().lower() in ("1", "true") else 0
                )
        return document

    async def _handle_response(self, response: httpx.Response, action: str) -> Dict[str, Any]:
        """Centralized response handling"""
        if response.status_code != 200:
            detail = response.text.strip() or f"HTTP {response.status_code} {response.reason_phrase}"
            logger.error(f"[RAGFlow] {action} Failed ({response.status_code}): {detail}")
            friendly_detail = self._translate_error(detail, action)
            raise RagFlowServiceError(friendly_detail)

        try:
            res_json = response.json()
        except ValueError as e:
            diagnosable = self._describe_non_json_response(response, action, e)
            logger.error(f"[RAGFlow] {action} 响应非 JSON: {diagnosable}")
            raise RagFlowServiceError(diagnosable) from e
        if res_json.get("code") != 0:
            msg = res_json.get('message') or ""
            logger.error(f"[RAGFlow] {action} Service Error: {msg}")
            friendly_detail = self._translate_error(msg, action)
            raise RagFlowServiceError(friendly_detail)
        
        return res_json.get("data", {})

    async def _request(
        self,
        method: str,
        url: str,
        *,
        action: str,
        timeout: float,
        **kwargs: Any,
    ) -> Any:
        """统一请求入口：把网络层异常包装成 RagFlowError 并记录异常类型。

        httpx 的异常字符串为空，所以日志里显式打印 ``type(e).__name__``，
        否则只会留下一条 ``... failed: `` 这样无法排查的记录。
        """
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.request(method, url, **kwargs)
                return await self._handle_response(resp, action)
        except httpx.TransportError as e:
            wrapped = _wrap_transport_error(e, action, timeout)
            logger.error(
                f"[RAGFlow] {action} 网络失败: {type(e).__name__}: {e!r} -> {wrapped}"
            )
            raise wrapped from e

    def _get_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

    # --- Dataset Management ---

    async def list_datasets(self, name: Optional[str] = None, page: int = 1, page_size: int = 100) -> List[Dict[str, Any]]:
        """List datasets, optionally filtering by name (Client-side filtering due to API permission issues)"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets"
        
        # RAGFlow limits page_size to <= 100. If larger, we fetch multiple pages of max size 100
        if page_size <= 100:
            params = {"page": page, "page_size": page_size}
            async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
                resp = await client.get(url, headers=self._get_headers(), params=params)
                data = await self._handle_response(resp, "List Datasets")
                
                if isinstance(data, list):
                    datasets = data
                elif isinstance(data, dict):
                    datasets = data.get("datasets") or data.get("items") or data.get("data") or []
                else:
                    datasets = []
        else:
            datasets = []
            start_offset = (page - 1) * page_size
            end_offset = start_offset + page_size
            
            ragflow_page_size = 100
            start_page = (start_offset // ragflow_page_size) + 1
            end_page = ((end_offset - 1) // ragflow_page_size) + 1
            
            async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
                for p in range(start_page, end_page + 1):
                    params = {"page": p, "page_size": ragflow_page_size}
                    resp = await client.get(url, headers=self._get_headers(), params=params)
                    data = await self._handle_response(resp, f"List Datasets Page {p}")
                    if isinstance(data, list):
                        page_data = data
                    elif isinstance(data, dict):
                        page_data = data.get("datasets") or data.get("items") or data.get("data") or []
                    else:
                        page_data = []
                    
                    if not page_data:
                        break
                    datasets.extend(page_data)
                    if len(page_data) < ragflow_page_size:
                        break
            
            slice_start = start_offset - (start_page - 1) * ragflow_page_size
            slice_end = slice_start + page_size
            datasets = datasets[slice_start:slice_end]

        datasets = [self._normalize_dataset(d) for d in datasets]

        # Client-side filtering
        if name:
            datasets = [d for d in datasets if d.get("name") == name]
            
        return datasets

    @staticmethod
    def _extract_dataset_page(data: Any) -> "tuple[List[Dict[str, Any]], Optional[int]]":
        """RAGFlow 各版本把 datasets / total 放在不同层级，这里统一归一。"""
        if isinstance(data, list):
            return data, None
        if isinstance(data, dict):
            items = data.get("datasets") or data.get("items") or data.get("data") or []
            raw_total = data.get("total")
            try:
                total = int(raw_total) if raw_total is not None else None
            except (TypeError, ValueError):
                total = None
            return (items if isinstance(items, list) else []), total
        return [], None

    async def lookup_datasets(
        self,
        ids: Sequence[str],
        *,
        timeout: float = DEFAULT_DATASET_LOOKUP_TIMEOUT,
    ) -> Optional[Dict[str, Dict[str, Any]]]:
        """按 id 定向问引擎「这几个库还在不在、有多少文档」。

        审批页只有当前这一页申请（默认 20 条）需要补库规模，若为此去拉全量
        清单（``list_all_datasets``：每页 20s 超时、最多 200 页），打开弹窗的
        耗时就被绑在引擎的库总数上，与「看 6 条申请」完全不成比例。

        返回 ``None`` 表示**问不出来**（网络失败、引擎忽略了 id 过滤）。
        调用方只能把它当作「确认存活 + 文档数」，不能反过来把未命中的库判成
        已删除：RAGFlow 各版本对 ``id`` 过滤的支持不一致，一旦忽略该参数，
        返回的就是第一页全部库，据此标红会误伤真实存在的库。
        """
        await self._ensure_config()
        wanted = [str(item) for item in ids if str(item or "").strip()]
        if not wanted:
            return {}

        url = f"{self.base_url}/api/v1/datasets"
        try:
            data = await self._request(
                "GET",
                url,
                action="Lookup Datasets",
                timeout=timeout,
                headers=self._get_headers(),
                params=[("id", item) for item in wanted]
                + [("page", 1), ("page_size", 100)],
            )
        except Exception as exc:  # noqa: BLE001 - 定向查询只影响展示，不该打断列表
            logger.warning(
                "[RAGFlow] 定向查询数据集失败（降级为本地快照）: %s: %s",
                type(exc).__name__,
                exc,
            )
            return None

        items, _total = self._extract_dataset_page(data)
        wanted_set = set(wanted)
        found: Dict[str, Dict[str, Any]] = {}
        for item in items:
            normalized = self._normalize_dataset(item)
            key = str(normalized.get("id") or "")
            if key in wanted_set:
                found[key] = normalized
        if not found:
            # 一个都没匹配到：多半是过滤没生效（返回了第一页全部库），
            # 这时「查不到」不等于「不存在」。
            return None
        return found

    async def list_all_datasets(
        self,
        concurrency: int = 4,
        max_pages: int = 200,
    ) -> List[Dict[str, Any]]:
        """按 total 翻完所有库。

        RAGFlow 的 page_size 上限是 100，而原来调用方传 1000 时只拼 10 页，
        库超过 1000 个就**静默丢库**。这里先取第一页拿 total，再并发取剩余页；
        并发过程中若有人建库，同一页可能重复出现，最后按 id 去重。
        """
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets"
        page_size = 100
        semaphore = asyncio.Semaphore(max(1, concurrency))

        async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as http:
            async def fetch(page: int) -> "tuple[List[Dict[str, Any]], Optional[int]]":
                async with semaphore:
                    resp = await http.get(
                        url,
                        headers=self._get_headers(),
                        params={"page": page, "page_size": page_size},
                    )
                    data = await self._handle_response(resp, f"List Datasets Page {page}")
                    return self._extract_dataset_page(data)

            first_items, total = await fetch(1)
            items = list(first_items)

            if total is None:
                # 拿不到 total：顺序翻到不足一页为止
                page = 2
                while len(first_items) == page_size and page <= max_pages:
                    first_items, _ = await fetch(page)
                    items.extend(first_items)
                    page += 1
            elif total > len(first_items):
                page_count = min(max_pages, -(-total // page_size))
                rest = await asyncio.gather(*(fetch(p) for p in range(2, page_count + 1)))
                for page_items, _ in rest:
                    items.extend(page_items)

        seen: set[str] = set()
        unique: List[Dict[str, Any]] = []
        for item in items:
            key = str(item.get("id") or "")
            if key and key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return [self._normalize_dataset(d) for d in unique]

    async def list_all_datasets_cached(self, *, refresh: bool = False) -> List[Dict[str, Any]]:
        """带 60s TTL 与单飞锁的全量列表：并发请求只让一个真去打 RAGFlow。"""
        # 缓存键是 base_url，而它要等 _ensure_config 之后才有值
        await self._ensure_config()
        key = self.base_url or ""
        if not refresh:
            cached = _datasets_cache.get(key)
            if cached and time.monotonic() - cached[0] < DATASET_LIST_TTL:
                return [dict(item) for item in cached[1]]

        lock = _datasets_cache_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if not refresh:
                cached = _datasets_cache.get(key)
                if cached and time.monotonic() - cached[0] < DATASET_LIST_TTL:
                    return [dict(item) for item in cached[1]]
            items = await self.list_all_datasets()
            _datasets_cache[key] = (time.monotonic(), [dict(item) for item in items])
            return [dict(item) for item in items]

    @classmethod
    def cached_datasets_snapshot(cls, base_url: Optional[str]) -> Optional[List[Dict[str, Any]]]:
        """降级用：不看 TTL，返回上次成功拉到的那份（RAGFlow 挂了好歹有得看）。"""
        cached = _datasets_cache.get(base_url or "")
        if not cached:
            return None
        return [dict(item) for item in cached[1]]

    # 不同 RAGFlow 发行版的「建库」字段契约不同（按 :meth:`create_dataset` 的
    # 阶梯降级顺序排列）：
    #   chunk_method            —— 官方 Python 版：chunk_method + description + permission
    #   chunk_method_no_desc    —— 接受 chunk_method、只拒 description 的发行版
    #                              （正式版源码），description 由 PUT 补写
    #   parse_type              —— Go 版内置解析器：parse_type(int, 1=BuiltIn) + parser_id，
    #                              并明确拒绝 description / chunk_method
    # 探测结果按 base_url 缓存，避免每次建库都多打一次被拒绝的请求。
    _create_contract_cache: Dict[str, str] = {}

    # 各发行版拒绝字段时的文案。只有命中这些提示才切换契约，
    # 避免把权限不足、模型未配置等真实错误也当成契约不匹配去重试。
    # 注意大小写不统一：rc3 源码返回 "Extra inputs are not permitted"，
    # 正式版源码返回小写 "extra inputs are not permitted"，匹配必须忽略大小写，
    # 否则正式版的报错会直接穿透给用户（既不切契约，也不补写描述）。
    _DATASET_CONTRACT_HINTS = (
        "parse_type is required",
        "parser_id is required",
        "extra inputs are not permitted",
    )

    # 「更新文档 / 更新切片」的 HTTP 方法也随发行版漂移：
    #   PATCH —— RAGFlow 0.25+（api/apps/restful_apis/*）与 1.0 Go 版；
    #   PUT   —— RAGFlow 0.24 及更早（api/apps/sdk/doc.py），且只注册了 PUT。
    # 先按 PATCH 发，只有对方明确回「方法不支持」时才回退 PUT，并把成功的方法
    # 按 base_url + 资源类型记住，避免每次写操作都多打一次被拒绝的请求。
    _write_method_cache: Dict[str, str] = {}

    # 「方法不支持」的两种表现：
    #   0.24 及更早：Werkzeug 405 被包成 HTTP 200 + code 100 +
    #                "<MethodNotAllowed '405: Method Not Allowed'>"；
    #   1.0 Go 版：gin 落到 NoRoute，返回 404 +
    #                {"message": "Not Found: /api/v1/datasets/…"}。
    # 只认这两类信号，避免把权限不足、名字重复等真实错误也当成方法问题重试。
    _METHOD_NOT_ALLOWED_HINTS = (
        "methodnotallowed",
        "method not allowed",
        "405",
        "not found: /api/",
    )

    @classmethod
    def is_method_not_allowed_error(cls, message: str) -> bool:
        msg = (message or "").lower()
        return any(hint in msg for hint in cls._METHOD_NOT_ALLOWED_HINTS)

    async def _write_with_method_fallback(
        self,
        *,
        cache_scope: str,
        url: str,
        action: str,
        payload: Dict[str, Any],
    ) -> Any:
        """按 PATCH 优先、PUT 兜底的顺序发一次「局部更新」写请求。

        RAGFlow 0.25 起把文档 / 切片的更新方法从 PUT 换成了 PATCH，老发行版
        又完全没有 PATCH 路由。方法错误只可能出现在第一次调用，所以把探测结果
        缓存起来；一旦确认是 PUT 契约，后续请求不再先撞一次 405。
        """
        key = f"{self.base_url or ''}|{cache_scope}"
        method = self._write_method_cache.get(key, "PATCH")
        try:
            data = await self._request(
                method,
                url,
                action=action,
                timeout=DEFAULT_WRITE_TIMEOUT,
                headers=self._get_headers(),
                json=payload,
            )
            return data
        except RagFlowServiceError as e:
            if method != "PATCH" or not self.is_method_not_allowed_error(str(e)):
                raise
            logger.info(
                f"[RAGFlow] {action} 不接受 PATCH，改回 PUT 重试"
                f"（base_url={self.base_url}）：{e}"
            )

        data = await self._request(
            "PUT",
            url,
            action=action,
            timeout=DEFAULT_WRITE_TIMEOUT,
            headers=self._get_headers(),
            json=payload,
        )
        self._write_method_cache[key] = "PUT"
        return data

    @classmethod
    def _looks_like_dataset_contract_error(cls, message: str) -> bool:
        msg = (message or "").lower()
        return any(hint in msg for hint in cls._DATASET_CONTRACT_HINTS)

    @classmethod
    def _rejects_description_only(cls, message: str) -> bool:
        """被拒的字段只有 description 时返回 True。

        说明该发行版接受 ``chunk_method``、只拒 ``description``（正式版源码即
        如此）。这种版本不该直接换成 parse_type 契约，先去掉 description 重试
        更稳；两边都不可用时再由调用方升级契约。
        """
        msg = (message or "").lower()
        if "not permitted" not in msg:
            return False
        return "description" in msg and "chunk_method" not in msg

    # 1.0 的 parser_id 合法值：general / qa / manual / table / paper / book /
    # laws / presentation / picture / one / audio / email。
    #   naive 是同一解析器的新名字；
    #   resume / tag 在 1.0 没有对应解析器，降级为 general（通用分块），
    #   否则前端选了「简历解析」会直接建库失败。
    _PARSE_TYPE_ID_ALIASES = {
        "naive": "general",
        "resume": "general",
        "tag": "general",
    }
    _PARSE_TYPE_DEGRADED = {"resume", "tag"}

    @classmethod
    def _resolve_parser_id(cls, chunk_method: Optional[str]) -> str:
        cm = (chunk_method or "general").strip().lower()
        mapped = cls._PARSE_TYPE_ID_ALIASES.get(cm, cm)
        if cm in cls._PARSE_TYPE_DEGRADED:
            logger.warning(
                f"[RAGFlow] RAGFlow 1.0 没有 parser_id={cm}，已降级为 {mapped}（通用分块）"
            )
        return mapped

    async def _post_create_dataset(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
            resp = await client.post(url, headers=self._get_headers(), json=payload)
            return await self._handle_response(resp, "Create Dataset")

    async def _create_dataset_with_chunk_method(
        self,
        url: str,
        name: str,
        description: str,
        chunk_method: str,
        *,
        include_description: bool = True,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"name": name}
        if include_description:
            payload["description"] = description
        payload["chunk_method"] = chunk_method
        payload["permission"] = "me"

        # If chunk_method is 'one', we don't need complex parser_config
        if chunk_method == "naive":
            # RAGFlow API: layout_recognize must be a string (e.g. "DeepDOC"), not bool
            payload["parser_config"] = {
                "chunk_token_num": 2048,
                "layout_recognize": "DeepDOC",
            }

        return await self._post_create_dataset(url, payload)

    async def _create_dataset_with_parse_type(
        self, url: str, name: str, chunk_method: str
    ) -> Dict[str, Any]:
        """1.0 契约：parse_type 是 int 枚举（1=BuiltIn，2=Pipeline）。

        该版本不接受 description（由 :meth:`_fill_description` 建库后补写），
        也不接受 chunk_method，解析方式改由 ``parser_id`` 指定。
        """
        payload: Dict[str, Any] = {
            "name": name,
            "parse_type": 1,
            "parser_id": self._resolve_parser_id(chunk_method),
        }
        if chunk_method == "naive":
            payload["parser_config"] = {
                "chunk_token_num": 2048,
                "layout_recognize": "DeepDOC",
            }
        return await self._post_create_dataset(url, payload)

    async def _update_dataset_description(self, dataset_id: str, description: str) -> None:
        """建库契约不接受 description 时（1.0 / 正式版源码），用 PUT 部分更新补写。"""
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}"
        try:
            async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
                resp = await client.put(
                    url, headers=self._get_headers(), json={"description": description}
                )
                await self._handle_response(resp, "Update Dataset Description")
        except Exception as e:  # noqa: BLE001 - 描述是附加信息，失败不应中断建库
            logger.warning(
                f"[RAGFlow] 补写数据集描述失败（id={dataset_id}）："
                f"{type(e).__name__}: {e}"
            )

    async def _fill_description(self, data: Any, description: str) -> None:
        """建库成功后，在需要时用 PUT 部分更新补写描述。"""
        if not description or not isinstance(data, dict):
            return
        dataset_id = data.get("id")
        if dataset_id:
            await self._update_dataset_description(dataset_id, description)

    async def _create_dataset_without_description(
        self, url: str, name: str, description: str, chunk_method: str
    ) -> Dict[str, Any]:
        """阶梯 2：保留 chunk_method、去掉 description，成功后 PUT 补写描述。"""
        data = await self._create_dataset_with_chunk_method(
            url, name, description, chunk_method, include_description=False
        )
        await self._fill_description(data, description)
        return data

    async def _create_dataset_via_parse_type(
        self, url: str, name: str, description: str, chunk_method: str
    ) -> Dict[str, Any]:
        """阶梯 3：parse_type + parser_id 契约，并记住探测结果。"""
        data = await self._create_dataset_with_parse_type(url, name, chunk_method)
        self._create_contract_cache[self.base_url] = "parse_type"
        await self._fill_description(data, description)
        return data

    async def create_dataset(self, name: str, description: str = "", chunk_method: str = "naive") -> Dict[str, Any]:
        """Create a new dataset (Knowledge Base)

        建库契约按发行版不同，按阶梯降级，只有对方明确拒绝字段时才继续下一级：

        1. ``chunk_method + description`` —— 官方 Python 版；
        2. ``chunk_method``（去掉 description）→ PUT 补写描述 —— 接受
           chunk_method、只拒 description 的发行版（正式版源码）；
        3. ``parse_type + parser_id``（不带 description）→ PUT 补写描述 ——
           Go 版 / 1.0。

        判断依据是错误文案里被拒的字段名，因此匹配必须忽略大小写：rc3 返回
        ``Extra inputs...``，正式版返回 ``extra inputs...``。默认仍先按第 1 级
        请求，官方版的请求内容与次数完全不变。
        """
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets"

        contract = self._create_contract_cache.get(self.base_url)
        if contract == "parse_type":
            data = await self._create_dataset_with_parse_type(url, name, chunk_method)
            await self._fill_description(data, description)
            return data

        if contract == "chunk_method_no_description":
            return await self._create_dataset_without_description(
                url, name, description, chunk_method
            )

        try:
            data = await self._create_dataset_with_chunk_method(
                url, name, description, chunk_method
            )
        except RagFlowServiceError as e:
            if not self._looks_like_dataset_contract_error(str(e)):
                raise

            if self._rejects_description_only(str(e)):
                logger.info(
                    f"[RAGFlow] Create Dataset 不接受 description，"
                    f"去掉该字段重试并在建库后补写（base_url={self.base_url}）：{e}"
                )
                try:
                    data = await self._create_dataset_without_description(
                        url, name, description, chunk_method
                    )
                except RagFlowServiceError as inner:
                    if not self._looks_like_dataset_contract_error(str(inner)):
                        raise
                    logger.info(
                        f"[RAGFlow] 去掉 description 仍被拒，"
                        f"改用 parse_type+parser_id 重试（base_url={self.base_url}）：{inner}"
                    )
                    return await self._create_dataset_via_parse_type(
                        url, name, description, chunk_method
                    )
                self._create_contract_cache[self.base_url] = "chunk_method_no_description"
                return data

            logger.info(
                f"[RAGFlow] Create Dataset 不接受 chunk_method 契约，"
                f"改用 parse_type+parser_id 重试（base_url={self.base_url}）：{e}"
            )
            return await self._create_dataset_via_parse_type(
                url, name, description, chunk_method
            )

        self._create_contract_cache[self.base_url] = "chunk_method"
        return data

    async def delete_datasets(self, dataset_ids: List[str]):
        """Delete datasets by IDs"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets"
        payload = {"ids": dataset_ids}
        
        async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
            resp = await client.request("DELETE", url, headers=self._get_headers(), json=payload)
            await self._handle_response(resp, "Delete Datasets")

    # --- Document Management ---

    async def count_documents(self, dataset_id: str) -> Optional[int]:
        """只要文档总数：上传前做配额校验，不值得把上千个文档全拉回来。"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents"
        async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
            resp = await client.get(
                url, headers=self._get_headers(), params={"page": 1, "page_size": 1}
            )
            data = await self._handle_response(resp, "Count Documents")
        if isinstance(data, dict):
            try:
                return int(data.get("total"))
            except (TypeError, ValueError):
                pass
            return len(self._extract_documents(data))
        if isinstance(data, list):
            return len(self._extract_documents(data))
        return None

    async def list_documents(self, dataset_id: str, name: Optional[str] = None, page: int = 1, page_size: int = 100) -> List[Dict[str, Any]]:
        """List documents in a dataset"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents"
        
        # RAGFlow limits page_size to <= 100. If larger, we fetch multiple pages of max size 100
        if page_size <= 100:
            params = {"page": page, "page_size": page_size}
            if name:
                params["name"] = name
                
            async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
                resp = await client.get(url, headers=self._get_headers(), params=params)
                data = await self._handle_response(resp, "List Documents")
                return [
                    self._normalize_document(d)
                    for d in self._extract_documents(data)
                ]
        else:
            documents = []
            start_offset = (page - 1) * page_size
            end_offset = start_offset + page_size
            
            ragflow_page_size = 100
            start_page = (start_offset // ragflow_page_size) + 1
            end_page = ((end_offset - 1) // ragflow_page_size) + 1
            
            async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
                for p in range(start_page, end_page + 1):
                    params = {"page": p, "page_size": ragflow_page_size}
                    if name:
                        params["name"] = name
                    resp = await client.get(url, headers=self._get_headers(), params=params)
                    data = await self._handle_response(resp, f"List Documents Page {p}")
                    page_data = self._extract_documents(data)
                        
                    if not page_data:
                        break
                    documents.extend(page_data)
                    if len(page_data) < ragflow_page_size:
                        break
            
            slice_start = start_offset - (start_page - 1) * ragflow_page_size
            slice_end = slice_start + page_size
            return [
                self._normalize_document(d)
                for d in documents[slice_start:slice_end]
            ]

    async def list_documents_page(
        self,
        dataset_id: str,
        page: int = 1,
        page_size: int = 100,
        name: Optional[str] = None,
    ) -> "tuple[List[Dict[str, Any]], Optional[int]]":
        """和 ``list_documents`` 一样取一页，但额外把 RAGFlow 的 total 带回来。

        老接口只回 ``List[dict]`` 且调用方众多（system / resource_square /
        metadata_rag / knowledge_health），改返回类型等于全线改动；这里单开一个
        方法给需要「真实总数」的分页调用方用。

        ``page_size > 100`` 时沿用 ``list_documents`` 的多页拼接逻辑（RAGFlow 单页
        上限 100），total 取**第一次响应**里的值——拼接过程中不会再拿一次 total，
        免得翻页途中有人上传导致分子分母对不上。
        """
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents"

        if page_size <= 100:
            params: Dict[str, Any] = {"page": page, "page_size": page_size}
            if name:
                params["name"] = name

            async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
                resp = await client.get(url, headers=self._get_headers(), params=params)
                data = await self._handle_response(resp, "List Documents")
            docs, total = self._extract_documents_page(data)
            return [self._normalize_document(d) for d in docs], total

        documents: List[Dict[str, Any]] = []
        start_offset = (page - 1) * page_size
        end_offset = start_offset + page_size

        ragflow_page_size = 100
        start_page = (start_offset // ragflow_page_size) + 1
        end_page = ((end_offset - 1) // ragflow_page_size) + 1
        total: Optional[int] = None

        async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as client:
            for p in range(start_page, end_page + 1):
                params = {"page": p, "page_size": ragflow_page_size}
                if name:
                    params["name"] = name
                resp = await client.get(url, headers=self._get_headers(), params=params)
                data = await self._handle_response(resp, f"List Documents Page {p}")
                page_data, page_total = self._extract_documents_page(data)
                if p == start_page:
                    total = page_total

                if not page_data:
                    break
                documents.extend(page_data)
                if len(page_data) < ragflow_page_size:
                    break

        slice_start = start_offset - (start_page - 1) * ragflow_page_size
        slice_end = slice_start + page_size
        return (
            [self._normalize_document(d) for d in documents[slice_start:slice_end]],
            total,
        )

    async def _list_all_documents(
        self,
        dataset_id: str,
        concurrency: int = 4,
        max_pages: int = 200,
    ) -> List[Dict[str, Any]]:
        """按 total 翻完某个库的所有文档，按 id 去重保序。

        与 ``list_all_datasets`` 同一套策略：先取第一页拿 total，再并发取剩余页。
        拿不到 total 时顺序翻到「不足一页」为止，用 ``max_pages`` 兜住死循环。
        """
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents"
        page_size = 100
        semaphore = asyncio.Semaphore(max(1, concurrency))

        async with httpx.AsyncClient(timeout=DEFAULT_METADATA_TIMEOUT) as http:
            async def fetch(page: int) -> "tuple[List[Dict[str, Any]], Optional[int]]":
                async with semaphore:
                    resp = await http.get(
                        url,
                        headers=self._get_headers(),
                        params={"page": page, "page_size": page_size},
                    )
                    data = await self._handle_response(
                        resp, f"List Documents Page {page}"
                    )
                    return self._extract_documents_page(data)

            first_items, total = await fetch(1)
            items = list(first_items)

            if total is None:
                page_no = 2
                while len(first_items) == page_size and page_no <= max_pages:
                    first_items, _ = await fetch(page_no)
                    items.extend(first_items)
                    page_no += 1
            elif total > len(first_items):
                page_count = min(max_pages, -(-total // page_size))
                rest = await asyncio.gather(
                    *(fetch(p) for p in range(2, page_count + 1))
                )
                for page_items, _ in rest:
                    items.extend(page_items)

        seen: set[str] = set()
        unique: List[Dict[str, Any]] = []
        for item in items:
            key = str(item.get("id") or "")
            if key and key in seen:
                continue
            seen.add(key)
            unique.append(self._normalize_document(item))
        return unique

    async def list_all_documents_cached(
        self, dataset_id: str, *, refresh: bool = False
    ) -> List[Dict[str, Any]]:
        """带 60s TTL 与单飞锁的全量文档列表：并发请求只让一个真去打 RAGFlow。"""
        # 缓存键含 base_url，而它要等 _ensure_config 之后才有值
        await self._ensure_config()
        key = f"{self.base_url or ''}|{dataset_id}"
        if not refresh:
            cached = _documents_cache.get(key)
            if cached and time.monotonic() - cached[0] < DOCUMENT_LIST_TTL:
                _documents_cache.move_to_end(key)
                return [dict(item) for item in cached[1]]

        lock = _documents_cache_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if not refresh:
                cached = _documents_cache.get(key)
                if cached and time.monotonic() - cached[0] < DOCUMENT_LIST_TTL:
                    _documents_cache.move_to_end(key)
                    return [dict(item) for item in cached[1]]
            items = await self._list_all_documents(dataset_id)
            _remember_documents(key, items)
            # 浅拷贝：调用方（端点会做过滤/排序）改到 dict 也不该污染缓存
            return [dict(item) for item in items]

    @classmethod
    def cached_documents_snapshot(
        cls, base_url: Optional[str], dataset_id: str
    ) -> Optional[List[Dict[str, Any]]]:
        """降级用：不看 TTL，返回上次成功拉到的该库文档快照。"""
        cached = _documents_cache.get(f"{base_url or ''}|{dataset_id}")
        if not cached:
            return None
        return [dict(item) for item in cached[1]]

    async def upload_document(
        self,
        dataset_id: str,
        file_name: str,
        blob: bytes,
        content_type: str = "application/octet-stream"
    ) -> Dict[str, Any]:
        """Upload a file to dataset"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents"
        
        # multipart/form-data doesn't use standard json headers
        headers = {"Authorization": f"Bearer {self.api_key}"}
        files = {"file": (file_name, blob, content_type or "application/octet-stream")}
        
        async with httpx.AsyncClient(timeout=DEFAULT_WRITE_TIMEOUT) as client:
            resp = await client.post(url, headers=headers, files=files)
            # Returns a list of uploaded docs in data
            data = await self._handle_response(resp, "Upload Document")
            clear_document_list_cache(dataset_id)
            return data[0] if isinstance(data, list) and len(data) > 0 else data

    async def delete_documents(self, dataset_id: str, document_ids: List[str]):
        """Delete documents from dataset"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents"
        payload = {"ids": document_ids}
        
        # Note: The API spec shows DELETE /api/v1/datasets/{dataset_id}/documents takes Body with ids
        # We need to verify if httpx.delete supports body or we use client.request
        # RAGFlow 侧要同步清理向量库中的 chunk，比普通 REST 调用慢，超时按写操作给。
        await self._request(
            "DELETE",
            url,
            action="Delete Documents",
            timeout=DEFAULT_WRITE_TIMEOUT,
            headers=self._get_headers(),
            json=payload,
        )
        clear_document_list_cache(dataset_id)

    async def update_document(
        self,
        dataset_id: str,
        document_id: str,
        *,
        name: Optional[str] = None,
        enabled: Optional[bool] = None,
        chunk_method: Optional[str] = None,
        parser_config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """部分更新文档：改名 / 启停 / 解析配置。

        RAGFlow 的 ``PUT /documents/{id}``（0.24 及更早）与
        ``PATCH /documents/{id}``（0.25+ / 1.0）只改传过去的字段，所以这里严格按
        「None = 不动」组装 payload —— 否则只想停用文档时会顺手把名字写成空。
        """
        await self._ensure_config()
        payload: Dict[str, Any] = {}
        if name is not None:
            payload["name"] = name
        if enabled is not None:
            # 必须发 0/1 整数，不能发 JSON 布尔：RAGFlow 1.0 的 Go 结构体是
            # ``Enabled *int``，0.25+ 的 Pydantic ``UpdateDocumentReq.enabled`` 也是
            # ``int``（lax 模式同样不做 bool→int），发 false 会被拒成
            # "Field: <enabled> - Message: <Input should be a valid integer> - Value: <False>"。
            # 0.24 及更早的 ``sdk/doc.py`` 是 ``int(req["enabled"])``，0/1 一样成立，
            # 所以整数是唯一跨版本安全的写法。
            payload["enabled"] = 1 if enabled else 0
        if chunk_method is not None:
            payload["chunk_method"] = chunk_method
        if parser_config is not None:
            payload["parser_config"] = parser_config
        if not payload:
            raise ValueError("update_document requires at least one field")

        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}"
        data = await self._write_with_method_fallback(
            cache_scope="documents",
            url=url,
            action="Update Document",
            payload=payload,
        )
        clear_document_list_cache(dataset_id)
        return data if isinstance(data, dict) else {}

    async def parse_documents(self, dataset_id: str, document_ids: List[str]):
        """Trigger parsing for documents"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/chunks"
        payload = {"document_ids": document_ids}
        
        await self._request(
            "POST",
            url,
            action="Parse Documents",
            timeout=DEFAULT_WRITE_TIMEOUT,
            headers=self._get_headers(),
            json=payload,
        )
        clear_document_list_cache(dataset_id)

    async def create_chunk(
        self,
        dataset_id: str,
        document_id: str,
        content: str,
        important_keywords: Optional[List[str]] = None,
        questions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """手工新增切片（QA / 笔记），content 必填。"""
        await self._ensure_config()
        payload: Dict[str, Any] = {"content": content}
        if important_keywords:
            payload["important_keywords"] = important_keywords
        if questions:
            payload["questions"] = questions
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}/chunks"
        data = await self._request(
            "POST",
            url,
            action="Create Chunk",
            timeout=DEFAULT_WRITE_TIMEOUT,
            headers=self._get_headers(),
            json=payload,
        )
        return data if isinstance(data, dict) else {}

    async def update_chunk(
        self,
        dataset_id: str,
        document_id: str,
        chunk_id: str,
        *,
        content: Optional[str] = None,
        available: Optional[bool] = None,
        important_keywords: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """改切片内容 / 启停 / 关键词。available=False 表示保留但不参与召回。"""
        await self._ensure_config()
        payload: Dict[str, Any] = {}
        if content is not None:
            payload["content"] = content
        if available is not None:
            # 这里与文档级 enabled 相反：``available`` 必须保持布尔。
            # 1.0 Go 版严格 ``raw.(bool)``（发 0/1 会被拒成 "`available` must be
            # a boolean"），0.25+ Python 版 ``_parse_available_flag`` 也吃布尔。
            payload["available"] = available
        if important_keywords is not None:
            payload["important_keywords"] = important_keywords
        if not payload:
            raise ValueError("update_chunk requires at least one field")

        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}/chunks/{chunk_id}"
        data = await self._write_with_method_fallback(
            cache_scope="chunks",
            url=url,
            action="Update Chunk",
            payload=payload,
        )
        return data if isinstance(data, dict) else {}

    async def delete_chunk(self, dataset_id: str, document_id: str, chunk_id: str) -> None:
        """删除单个切片。

        注意：``DELETE /documents/{id}/chunks/{chunk_id}`` 这个路由**任何发行版
        都没有**（0.24 把 PUT 挂在 ``chunks/{chunk_id}`` 上、0.25+/1.0 换成
        PATCH），删除切片一律走「文档级 + chunk_ids」批量接口：
        ``DELETE /documents/{id}/chunks`` + ``{"chunk_ids": [...]}``。
        发旧路径只会拿到 405 ``<MethodNotAllowed>``。
        """
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}/chunks"
        await self._request(
            "DELETE",
            url,
            action="Delete Chunk",
            timeout=DEFAULT_WRITE_TIMEOUT,
            headers=self._get_headers(),
            json={"chunk_ids": [chunk_id]},
        )
        # 删除会改 chunk_count，别让文档列表在 60s 内还显示旧数量
        clear_document_list_cache(dataset_id)

    async def list_document_chunks(
        self,
        dataset_id: str,
        document_id: str,
        page: int = 1,
        page_size: int = 30
    ) -> Dict[str, Any]:
        """List chunks of a document"""
        await self._ensure_config()
        url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}/chunks"
        
        # RAGFlow limits page_size to <= 100. If larger, we fetch multiple pages of max size 100
        if page_size <= 100:
            params = {"page": page, "page_size": page_size}
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(url, headers=self._get_headers(), params=params)
                return await self._handle_response(resp, "List Chunks")
        else:
            merged_chunks = []
            doc_meta = {}
            start_offset = (page - 1) * page_size
            end_offset = start_offset + page_size
            
            ragflow_page_size = 100
            start_page = (start_offset // ragflow_page_size) + 1
            end_page = ((end_offset - 1) // ragflow_page_size) + 1
            
            async with httpx.AsyncClient(timeout=20.0) as client:
                for p in range(start_page, end_page + 1):
                    params = {"page": p, "page_size": ragflow_page_size}
                    resp = await client.get(url, headers=self._get_headers(), params=params)
                    data = await self._handle_response(resp, f"List Chunks Page {p}")
                    
                    if isinstance(data, dict):
                        page_chunks = data.get("chunks") or []
                        if not doc_meta and "doc" in data:
                            doc_meta = data["doc"]
                    else:
                        page_chunks = []
                        
                    if not page_chunks:
                        break
                    merged_chunks.extend(page_chunks)
                    if len(page_chunks) < ragflow_page_size:
                        break
            
            slice_start = start_offset - (start_page - 1) * ragflow_page_size
            slice_end = slice_start + page_size
            return {
                "chunks": merged_chunks[slice_start:slice_end],
                "doc": doc_meta
            }

    async def chat_stream(
        self, 
        query: str, 
        conversation_id: str, 
        history: List[Dict[str, Any]] = None,
        config: Optional[Dict[str, Any]] = None
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Stream chat response from RAGFlow.
        
        Args:
            query: The user's question.
            conversation_id: ID for the session (mapped to RAGFlow's conversation_id).
            history: Optional list of previous messages (if stateless).
            config: Engine config containing 'app_id' (REQUIRED for RAGFlow).
        
        Yields:
            Standardized chat chunks.
        """
        await self._ensure_config()
        
        if not config or "app_id" not in config:
            yield {
                "content": "⚠️ **Configuration Error**: Missing `app_id` in Agent Engine Config.\nPlease contact administrator.",
                "type": "error"
            }
            return

        app_id = config["app_id"]
        url = f"{self.base_url}/api/v1/agents_openai/{app_id}/chat/completions"
        
        # Construct OpenAI-compatible Payload
        # NOTE: We remove 'session_id' because RAGFlow's OpenAI endpoint throws 'Session not found' 
        # if the ID doesn't exist server-side. We rely on passing full 'messages' history (Stateless mode).
        payload = {
            "model": "ragflow", # Required but ignored
            "messages": history or [{"role": "user", "content": query}],
            "stream": True
        }
        
        # Optional: Add top_p, temperature if present in config
        if "temperature" in config:
            payload["temperature"] = config["temperature"]

        logger.info(f"[RAGFlow OpenAI-Compatible] Request: {url}")

        async with httpx.AsyncClient(timeout=60.0) as client:
            try:
                async with client.stream("POST", url, headers=self._get_headers(), json=payload) as response:
                    if response.status_code != 200:
                        err_text = (await response.read()).decode("utf-8", errors="replace")
                        logger.error(
                            f"[RAGFlow] Agent chat failed ({response.status_code}) {url}: {err_text[:300]}"
                        )
                        # RAGFlow 1.0 起移除了 /api/v1/agents_openai/{app_id}/chat/completions，
                        # 该路由会直接 404；这里给出可定位的提示，而不是把原始报文抛给用户。
                        if response.status_code == 404:
                            yield {
                                "type": "error",
                                "content": (
                                    "⚠️ **RAGFlow 对话接口不可用（404）**："
                                    f"`{url}` 不存在。RAGFlow 1.0 已移除 "
                                    "`/api/v1/agents_openai/{app_id}/chat/completions`，"
                                    "请确认该 Agent 应用是否仍支持此接入方式，"
                                    "或联系管理员调整 RAGFlow 引擎配置。"
                                ),
                            }
                            return
                        yield {
                            "content": f"**RAGFlow Error** ({response.status_code}): {err_text}",
                            "type": "error"
                        }
                        return

                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        
                        if line.startswith("data:"):
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            
                            try:
                                data = json.loads(data_str)
                                
                                # OpenAI Format Parsing
                                if "choices" in data and len(data["choices"]) > 0:
                                    choice = data["choices"][0]
                                    delta = choice.get("delta", {})
                                    
                                    # 1. Answer Content
                                    if "content" in delta:
                                        yield {
                                            "content": delta["content"],
                                            "type": "answer"
                                        }
                                    
                                    # 2. Citations/References (Deep extraction)
                                    # RAGFlow can put this in delta.reference, choice.reference, or even data.reference
                                    ref_data = (
                                        delta.get("reference") or 
                                        choice.get("reference") or 
                                        data.get("reference") or
                                        choice.get("citations")
                                    )
                                    
                                    if ref_data:
                                        raw_chunks = []
                                        if isinstance(ref_data, dict):
                                            # Normalize dictionary keyed by ID (common in RAGFlow)
                                            chunks_obj = ref_data.get("chunks", {})
                                            if isinstance(chunks_obj, dict):
                                                for cid, cinfo in chunks_obj.items():
                                                    if isinstance(cinfo, dict):
                                                        cinfo["id"] = str(cid) # Use key as ID for matching
                                                        raw_chunks.append(cinfo)
                                            elif isinstance(chunks_obj, list):
                                                raw_chunks = chunks_obj
                                        
                                        normalized_refs = []
                                        for ref in raw_chunks:
                                            # Priority name fields for RAGFlow documents
                                            doc_name = (
                                                ref.get("document_name") or 
                                                ref.get("document_keyword") or 
                                                ref.get("doc_name") or 
                                                ref.get("docnm_kwd") or 
                                                "Unknown Document"
                                            )
                                            
                                            normalized_refs.append({
                                                "id": ref.get("id"),
                                                "doc_name": doc_name,
                                                "content": ref.get("content") or ref.get("content_with_weight") or "",
                                                "similarity": ref.get("similarity", 0.0),
                                                "chunk_id": ref.get("chunk_id") or ref.get("id")
                                            })
                                        
                                        if normalized_refs:
                                            yield {
                                                "type": "citation",
                                                "data": normalized_refs
                                            }
                            except Exception:
                                pass
            except Exception as e:
                logger.error(f"RAGFlow Stream Error: {type(e).__name__}: {e!r}")
                yield {
                    "content": f"**Connection Error**: {type(e).__name__}: {e!r}",
                    "type": "error"
                }

    async def retrieve(
        self, 
        query: str, 
        dataset_ids: List[str], 
        top_n: int = 5,
        similarity_threshold: float = 0.5,
        vector_similarity_weight: float = 0.3,
        vector_candidate_top_k: int = RAGFLOW_VECTOR_CANDIDATE_TOP_K,
    ) -> List[Dict[str, Any]]:
        """
        Retrieve chunks from specific datasets with robust auto-retry on network errors or 5xx failures.

        参数语义严格对齐 RAGFlow 官方定义（top_k 与 page_size 不是一回事）：

        - ``top_n`` → 上游 ``page_size``，即最终返回给调用方的片段条数（控制台 UI 的「前 n 条」）；
        - ``vector_candidate_top_k`` → 上游 ``top_k``，即参与向量余弦计算的候选池深度，
          默认保持 RAGFlow 官方值 1024。把它设成「前 n 条」会压缩召回池，
          导致阈值过滤后凑不满条数，这也是此前平台效果弱于控制台的原因。

        Args:
            query: User question.
            dataset_ids: List of dataset IDs.
            top_n: 最终返回条数（映射到上游 page_size）。
            similarity_threshold: Minimum similarity score.
            vector_similarity_weight: Weight for vector search (0-1). Remaining is full-text weight.
            vector_candidate_top_k: 向量候选池深度（映射到上游 top_k），默认 1024。
        """
        await self._ensure_config()
        
        url = f"{self.base_url}/api/v1/retrieval"
        payload = {
            "question": query,
            "dataset_ids": dataset_ids,
            "top_k": max(1, int(vector_candidate_top_k)),
            "page_size": max(1, int(top_n)),
            "similarity_threshold": similarity_threshold,
            "vector_similarity_weight": vector_similarity_weight
        }
        
        # [Log] Request Payload
        logger.info(f"[RAGFlowClient] Retrieval Request Payload: {json.dumps(payload, ensure_ascii=False)}")
        
        max_attempts = 2
        last_exception: Optional[BaseException] = None
        timeout_val = await self._resolve_retrieve_timeout()

        for attempt in range(1, max_attempts + 1):
            try:
                async with httpx.AsyncClient(timeout=timeout_val) as client:
                    response = await client.post(url, headers=self._get_headers(), json=payload)
                    
                    if response.status_code == 200:
                        res_json = response.json()
                        
                        if res_json.get("code") == 0:
                            chunks = res_json.get("data", [])
                            # Normalize chunks
                            if isinstance(chunks, dict):
                                chunks = chunks.get("chunks", [])
                            
                            # [Log] Response Summary
                            logger.info(f"[RAGFlowClient] Retrieval Success. Found {len(chunks) if chunks else 0} chunks. (Query: {query[:20]}...)")
                            
                            normalized_chunks = []
                            if isinstance(chunks, list):
                                for chunk in chunks:
                                    # Robust document name extraction
                                    doc_name = (
                                        chunk.get("document_keyword") or
                                        chunk.get("doc_name") or 
                                        chunk.get("docnm_kwd") or 
                                        chunk.get("doc_nm") or 
                                        chunk.get("document_name") or 
                                        chunk.get("source") or 
                                        "Unknown Document"
                                    )
                                    
                                    if doc_name == "Unknown Document":
                                         logger.debug(f"[RAGFlow] Missing doc_name in retrieval chunk: {json.dumps(chunk, ensure_ascii=False)}")
 
                                    positions = chunk.get("positions")
                                    page_no = chunk.get("page_no") or chunk.get("page_num")
                                    if not page_no and isinstance(positions, list) and len(positions) > 0:
                                        first_pos = positions[0]
                                        if isinstance(first_pos, list) and len(first_pos) > 0:
                                            page_no = first_pos[0]
                                        elif isinstance(first_pos, dict):
                                            page_no = first_pos.get("page_no") or first_pos.get("page_num")

                                    normalized_chunks.append({
                                        "doc_name": doc_name,
                                        "content": chunk.get("content_with_weight") or chunk.get("content") or str(chunk),
                                        "similarity": chunk.get("similarity", 0.0),
                                        "chunk_id": chunk.get("chunk_id") or chunk.get("id"),
                                        "doc_id": chunk.get("doc_id") or chunk.get("document_id"),
                                        "dataset_id": chunk.get("dataset_id"),
                                        "positions": positions,
                                        "page_no": page_no
                                    })
                            return normalized_chunks
                        else:
                            raw_msg = str(res_json.get("message") or "")
                            logger.error(
                                f"[RAGFlow] Retrieval Service Error (code={res_json.get('code')}): {raw_msg}"
                            )
                            raise RagFlowServiceError(self._translate_error(raw_msg, "Retrieval"))
                    elif response.status_code >= 500:
                        raw_msg = response.text.strip() or f"HTTP {response.status_code} {response.reason_phrase}"
                        logger.error(f"[RAGFlow] Retrieval HTTP Error {response.status_code}: {raw_msg}")
                        raise RagFlowTransientError(
                            f"RAGFlow Retrieval 上游错误 {response.status_code}: {raw_msg}"
                        )
                    else:
                        raw_msg = response.text.strip() or f"HTTP {response.status_code} {response.reason_phrase}"
                        logger.error(f"[RAGFlow] Retrieval HTTP Error {response.status_code}: {raw_msg}")
                        raise RagFlowServiceError(self._translate_error(raw_msg, "Retrieval"))
            except httpx.TransportError as e:
                # httpx 异常 str() 为空，必须显式记录异常类型，否则日志只剩一行空白。
                wrapped = _wrap_transport_error(e, "Retrieval", timeout_val)
                last_exception = wrapped
                logger.warning(
                    f"[RAGFlow] Retrieval attempt {attempt} failed: "
                    f"{type(e).__name__}: {e!r} -> {wrapped}"
                )
                if not wrapped.retryable:
                    break
            except RagFlowError as e:
                last_exception = e
                logger.warning(
                    f"[RAGFlow] Retrieval attempt {attempt} failed: {type(e).__name__}: {e}"
                )
                if not e.retryable:
                    break
            except Exception as e:
                last_exception = e
                logger.warning(
                    f"[RAGFlow] Retrieval attempt {attempt} failed: {type(e).__name__}: {e!r}"
                )

            if attempt < max_attempts:
                await asyncio.sleep(attempt * 0.5)

        if last_exception is None:  # pragma: no cover - 循环内必然产生异常
            last_exception = RagFlowUnavailableError("RAGFlow Retrieval 失败：未知原因")
        logger.error(
            f"[RAGFlow] Retrieval failed after {max_attempts} attempt(s) "
            f"(timeout={timeout_val:g}s). Last exception: "
            f"{type(last_exception).__name__}: {last_exception}"
        )
        raise last_exception

    async def _resolve_retrieve_timeout(self) -> float:
        """检索超时：优先取系统配置 ``<prefix>_retrieve_timeout``，否则用默认值。"""
        try:
            cfg_timeout = await ConfigService.get(f"{self.config_prefix}_retrieve_timeout")
            if cfg_timeout:
                return float(cfg_timeout)
        except Exception as e:
            logger.warning(
                f"[RAGFlow] 读取 {self.config_prefix}_retrieve_timeout 失败，"
                f"使用默认值 {DEFAULT_RETRIEVE_TIMEOUT:g}s: {type(e).__name__}: {e!r}"
            )
        return DEFAULT_RETRIEVE_TIMEOUT

    async def open_document_stream(
        self,
        document_id: str,
        *,
        dataset_id: str | None = None,
    ):
        """流式下载文档，返回 ``(chunks, filename, content_type)``。

        预览/下载以前是 ``resp.content`` 整块读进内存：上传上限 256MB，
        几个人同时预览大文件就够把进程内存推上去。改成边读边发之后，
        响应体多大都不再等于内存占用。

        错误必须在返回前判掉（JSON 体说明是业务错误），否则浏览器会「下载」
        到一个写着报错的 JSON 文件。流中途断开只能让浏览器拿到截断文件——
        这是流式传输的固有代价，比整块 OOM 划算。
        """
        await self._ensure_config()
        if dataset_id:
            url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}"
        else:
            url = f"{self.base_url}/api/v1/document/get/{document_id}"

        client = httpx.AsyncClient(timeout=60.0)
        try:
            request = client.build_request("GET", url, headers=self._get_headers())
            response = await client.send(request, stream=True)
        except Exception:
            await client.aclose()
            raise

        try:
            if response.status_code != 200:
                body = (await response.aread()).decode("utf-8", "replace")
                hint = ""
                if not dataset_id and response.status_code == 404:
                    hint = (
                        "（RAGFlow 1.0 已移除 /api/v1/document/get，"
                        "请提供 dataset_id 走数据集作用域下载接口）"
                    )
                raise Exception(
                    f"RAGFlow document download failed ({response.status_code}): {body}{hint}"
                )

            content_type = response.headers.get("content-type", "application/octet-stream")
            # 数据集下载正常返回原始字节；返回 JSON 说明是业务错误
            if "application/json" in content_type.lower():
                body = (await response.aread()).decode("utf-8", "replace")
                try:
                    payload = json.loads(body)
                except Exception:
                    payload = {}
                message = payload.get("message") if isinstance(payload, dict) else None
                raise Exception(f"RAGFlow document download failed: {message or body[:200]}")

            content_disposition = response.headers.get("content-disposition", "")
            filename = "document"
            if "filename=" in content_disposition:
                import urllib.parse

                raw_fn = content_disposition.split("filename=")[-1].strip('"')
                filename = urllib.parse.unquote(raw_fn)
        except Exception:
            await response.aclose()
            await client.aclose()
            raise

        async def _iterate():
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()
                await client.aclose()

        return _iterate(), filename, content_type

    async def download_document(
        self,
        document_id: str,
        *,
        dataset_id: str | None = None,
    ) -> tuple[bytes, str, str]:
        """
        Download document binary content from RAGFlow.
        Prefer dataset-scoped API; falls back to legacy /document/get when dataset_id is omitted.
        Returns: (content, filename, content_type)
        """
        await self._ensure_config()
        if dataset_id:
            url = f"{self.base_url}/api/v1/datasets/{dataset_id}/documents/{document_id}"
        else:
            url = f"{self.base_url}/api/v1/document/get/{document_id}"

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(url, headers=self._get_headers())
            if resp.status_code == 200:
                content_type = resp.headers.get("content-type", "application/octet-stream")
                # Dataset download returns raw file bytes; JSON means business error.
                if "application/json" in content_type.lower():
                    try:
                        payload = resp.json()
                    except Exception:
                        payload = {}
                    message = payload.get("message") if isinstance(payload, dict) else None
                    raise Exception(
                        f"RAGFlow document download failed: {message or resp.text[:200]}"
                    )

                content_disposition = resp.headers.get("content-disposition", "")
                filename = "document"
                if "filename=" in content_disposition:
                    import urllib.parse
                    raw_fn = content_disposition.split("filename=")[-1].strip('"')
                    filename = urllib.parse.unquote(raw_fn)

                return resp.content, filename, content_type
            hint = ""
            if not dataset_id and resp.status_code == 404:
                hint = (
                    "（RAGFlow 1.0 已移除 /api/v1/document/get，"
                    "请提供 dataset_id 走数据集作用域下载接口）"
                )
            raise Exception(
                f"RAGFlow document download failed ({resp.status_code}): {resp.text}{hint}"
            )

