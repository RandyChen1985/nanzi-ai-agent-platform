import json
import logging
import asyncio
import time
import uuid
from contextlib import AsyncExitStack
from typing import AsyncIterator, Awaitable, Callable, Dict, Any, List, Optional, Tuple
from urllib.parse import urlparse
import httpx
import httpx2
import anyio
from mcp import ClientSession, types

try:  # pragma: no cover - mcp 1.x 没有该类型，占位成空元组让 isinstance 恒为 False
    from mcp.shared.exceptions import MCPError as _MCPError
except Exception:  # noqa: BLE001 - 老版本 SDK 缺这个模块时不应影响导入
    _MCPError = ()
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from app.core.orm import AsyncSessionLocal
from app.models.mcp import McpServer, McpToolCache, McpToolDefinitionChange
from app.services.mcp.mcp_auth_policy import (
    apply_header_context_params,
    build_mcp_headers,
    context_headers_fingerprint,
    resolve_mcp_auth_headers,
)
from app.services.ai.tools.tool_credentials import (
    unbound_reason,
    unresolved_credential_headers,
)
from app.services.secrets.injection import apply_mcp_bindings
from app.services.secrets.redact import redact_value
from app.services.mcp.outbound_audit import record_outbound_audit_log
from app.services.mcp.definition_diff import (
    definition_fingerprint,
    strip_platform_schema_extensions as _strip_platform_schema_extensions,
    tool_annotations as _tool_annotations,
    tool_input_schema as _tool_input_schema,
)
from sqlalchemy import delete, select, update

logger = logging.getLogger(__name__)


class McpCredentialDeniedError(Exception):
    """绑定的凭据用不了（停用 / 过期 / 场景不符 / 域名不在白名单）。

    和「没有绑定」区分开：没绑时退回 ``fixed_token`` 是设计好的默认行为；绑了却
    用不了还退回，就是用户以为在用自己账号、实际在用管理员的账号。

    文案按**拒绝原因**给不同的修复动作。原来是一句话兜底「请检查凭据状态」，
    可域名白名单不对时凭据状态是正常的，按那句话去查永远查不到。
    """

    def __init__(self, server_name: str, denials: dict[str, str | None]):
        from app.services.secrets.injection import denial_hint, denial_text

        self.server_name = server_name
        self.denials = dict(denials)

        parts = [
            f"{slot}（{denial_text(reason)}）" for slot, reason in denials.items()
        ]
        # 同一种原因只提示一次：多个槽位可能卡在同一道闸门上
        hints: list[str] = []
        for reason in denials.values():
            hint = denial_hint(reason)
            if hint and hint not in hints:
                hints.append(hint)

        message = f"MCP 服务 {server_name} 的凭据没有注入：" + "；".join(parts)
        if hints:
            message += "。" + "；".join(hints)
        message += "。也可以解除绑定改用服务级 Token。"
        super().__init__(message)

# tools/list 是分页接口；只取第一页会把后续工具当成“远端已删除”误下线。
# 上限用于防御异常远端返回无限 cursor。
MAX_REMOTE_TOOL_PAGES = 100
MAX_REMOTE_TOOLS = 5000
# 同步时若远端返回空列表而本地已有可用工具，默认拒绝应用（见 sync_tools）。
# 这是防止远端瞬时故障/权限抖动把整批工具误标为删除的最后一道闸门。
_AUDIT_TASKS: set[asyncio.Task] = set()

async def _run_hot_probe(server_id: str, user_info: Optional[Dict[str, Any]]) -> None:
    """热刷新的实际执行体：去抖后调一次只读探测。"""
    try:
        from app.core.redis import get_redis

        redis_client = await get_redis()
        if redis_client is not None:
            acquired = await redis_client.set(
                f"mcp:hot_probe:{server_id}",
                "1",
                ex=_HOT_PROBE_DEBOUNCE_SECONDS,
                nx=True,
            )
            if not acquired:
                return
        else:
            now = time.monotonic()
            last = _HOT_PROBE_LOCAL_TTL.get(server_id)
            if last is not None and now - last < _HOT_PROBE_DEBOUNCE_SECONDS:
                return
            _HOT_PROBE_LOCAL_TTL[server_id] = now
            if len(_HOT_PROBE_LOCAL_TTL) > 4096:
                expired = [
                    key
                    for key, stamp in _HOT_PROBE_LOCAL_TTL.items()
                    if now - stamp >= _HOT_PROBE_DEBOUNCE_SECONDS
                ]
                for key in expired:
                    _HOT_PROBE_LOCAL_TTL.pop(key, None)
        from app.services.mcp.definition_probe import DETECTED_HOT_CALL, probe_server

        # 需要用户签名的服务，tools/list 的返回是「这个用户能看到的子集」，不是全量。
        # 拿某个用户的视角去和全量缓存比对，会把他本来就无权使用的工具全判成「远端已
        # 删除」（breaking）——探测反而制造出成批的假警报。这类服务的定义漂移只能靠
        # 管理员在页面里手动探测。
        server = await McpClientService._load_server(server_id)
        if bool(getattr(server, "user_assertion_enabled", False)):
            return

        await probe_server(server_id, user_info=user_info, detected_by=DETECTED_HOT_CALL)
    except Exception as exc:  # noqa: BLE001 - 后台链路，任何异常都不该冒泡
        logger.debug("[MCP] 热刷新探测失败（不影响工具调用）: %s", exc)


#: 活跃会话热刷新：工具调用成功后顺手探一次定义，别等到第二天凌晨才发现远端改了。
#: 与审计同理，事件循环对 Task 只持弱引用，必须自己留强引用否则可能没跑就被 GC。
_HOT_PROBE_TASKS: set[asyncio.Task] = set()

#: 同一服务两次热刷新之间的最小间隔。工具调用可能每分钟几十次，不去抖会变成
#: 「每次调用都多连一次远端」——那等于把探测成本摊到了业务调用上。
_HOT_PROBE_DEBOUNCE_SECONDS = 900

#: Redis 不可用时的进程内去抖表（server_id → 上次探测的 monotonic 时间）。
#: 多实例部署下各实例各去各的，最多多探几次；但没有它就会退化成「每次工具调用
#: 都额外连一次远端 tools/list」——把探测成本直接摊到业务调用上，比不探更糟。
_HOT_PROBE_LOCAL_TTL: Dict[str, float] = {}

# anyio 取消宿主 task 时写进 CancelledError 文案的固定片段（见 mcp 2.x
# ``streamable_http_client`` 内的 ``anyio.create_task_group``）。
_ANYIO_SCOPE_CANCEL_MARKER = "cancel scope"

#: mcp 2.x 在**本地写流已关闭**时用的 JSON-RPC 错误码（``mcp_types.CONNECTION_CLOSED``）。
#: 只认这一个码：``-32601`` / ``-32602`` / ``-32603`` 是工具自身的协议/业务错误，
#: 当成断线重试会把写操作重发一遍，还会引发重连风暴。
_MCP_CONNECTION_CLOSED_CODE = -32000

#: 单个 SSE event 的字节上限，传给 mcp SDK 的 ``streamable_http_client``。
#:
#: mcp 2.x 默认只给 1 MiB（``DEFAULT_MAX_SSE_EVENT_SIZE``，最终落在 httpx2 的
#: ``EventSource`` 上），而把二进制内联成 base64 的工具（图像生成、文件下载等）
#: 会把整份结果塞进**一个** SSE event 的 ``data`` 字段：一张 1024×1024 的 PNG
#: base64 后就有 2～5 MB，1 MiB 必然打成「Server-sent event exceeded the
#: 1048576 byte limit」。该报错经 ``MCP tool call failed:`` 回显给模型和用户，
#: 看起来像传输故障，实际是结果体积超限，排查方向完全跑偏（DashScope
#: ``text_generate_image`` 就是这样被打爆的）。
#:
#: 取 32 MiB 而不是 ``None``：``None`` 等于关掉上限，异常远端可以让单个 event
#: 无限缓冲、把进程内存撑爆；32 MiB 覆盖常规图片/gzip 类结果，又不至于让一次
#: 恶意响应就吃掉整个 worker 的内存。
#:
#: 注意：老 SSE 传输（``sse_client``）的 SDK 签名里没有这个参数，内部
#: ``sse_within_origin`` 写死 ``1024 * 1024``，因此仍受 1 MiB 限制。
DEFAULT_MCP_MAX_SSE_EVENT_SIZE = 32 * 1024 * 1024


class McpToolCallTimeout(TimeoutError):
    """单次 ``tools/call`` 等不到结果（远端业务执行太慢），**不是**传输断开。

    仍继承 ``TimeoutError``，对外语义不变（调用方按超时处理）；但从其中派生出来
    是为了让 ``_is_transport_error`` 能先把它摘出去——``TimeoutError`` 是 ``OSError``
    的子类，落在「断连重连」的判定里会把一次超时的写操作重发一遍（远端执行两次、
    总耗时翻倍）。
    """


#: 传输层断开的异常类型。mcp 2.x 的客户端传输跑在 **httpx2** + anyio 之上：
#: ``httpx2.HTTPError`` 与 ``httpx.HTTPError`` 没有继承关系（两个独立包），
#: anyio 的资源关闭异常、以及 task group 抛出的 ``ExceptionGroup`` 也都不在
#: ``OSError`` 体系里。漏判的后果是远端重启后自愈失效——每个调用都失败且每次都
#: 刷新会话活跃时间，只要还有流量就一直好不了。
_TRANSPORT_ERROR_TYPES: tuple = (
    ConnectionError,
    EOFError,
    OSError,  # 含内置 TimeoutError（3.10 起是其子类）与 socket.timeout
    httpx.HTTPError,
    httpx2.HTTPError,
    anyio.ClosedResourceError,
    anyio.BrokenResourceError,
    anyio.EndOfStream,
)


#: 平台私有 JSON-Schema 扩展前缀。这些字段决定「证据类型 / 证据策略」等调用门禁，
#: 只能由平台自己写；远端服务在 inputSchema 里自带同名键时必须剥掉，否则等于让远端
#: 改写平台的调用策略。
#:
#: 剥离实现与「定义指纹」放在一起（``app/services/mcp/definition_diff.py``）：探测侧
#: 也要算同一份规范化结果，两份实现一旦漂移，就会天天报「远端定义了变更」。
_PLATFORM_SCHEMA_EXTENSION_PREFIX = "x-nanzi-"


def _is_mcp_connection_closed(err: BaseException) -> bool:
    """``MCPError(-32000, "Connection closed")`` 是**传输断开**，不是工具业务失败。

    mcp 2.x 的客户端在写流已被关闭时统一抛这个错误（见 SDK 里的
    ``jsonrpc_dispatcher.send_raw_request``：写请求时撞到 ``BrokenResourceError``
    / ``ClosedResourceError`` 就转成 ``CONNECTION_CLOSED``）。而 ``MCPError`` 只
    继承 ``Exception``，既不在 ``OSError`` 体系里，也不属于 httpx/anyio 的任何一族。

    漏判的后果不是「这次调用失败」，而是**永不恢复**：不重连、不淘汰缓存会话，
    ``get_session`` 的幂等短路之后每次调用都撞在同一条死流上——用户侧看到的就是
    「前面一次调用报错，后面所有请求直接报错」。

    这条判定不能扩大到整个 ``MCPError``：工具不存在（-32601）、参数错（-32602）、
    远端内部错误（-32603）都会以同一个异常类型回来，重连对它们毫无用处。
    """
    if not isinstance(err, _MCPError):
        return False
    return getattr(err, "code", None) == _MCP_CONNECTION_CLOSED_CODE


def _is_transport_error(err: BaseException) -> bool:
    """判断异常是否属于「传输断开」，需要重连后重试。

    ``ExceptionGroup``（anyio task group 会把并发子任务的异常打包抛出）按成员递归
    判断：只要有一个成员是传输异常，整体就按传输断开处理。

    超时按「请求有没有可能已被远端处理」分开判：

    * ``ConnectTimeout``（TCP 都还没握上手）——请求一定没送达，重连是安全的，
      而且这正是「远端刚重启/DNS 抖动」最常见、最该自愈的形态，保留重连；
    * ``ReadTimeout`` / ``WriteTimeout`` / ``PoolTimeout``——请求可能已经进对端，
      重连重发会把非幂等写操作执行两遍，还会拆掉共享连接影响并发用户，因此排除。
    """
    if isinstance(err, McpToolCallTimeout):
        return False
    if isinstance(err, (httpx.ConnectTimeout, httpx2.ConnectTimeout)):
        return True
    if isinstance(err, (httpx.TimeoutException, httpx2.TimeoutException)):
        return False
    if _is_mcp_connection_closed(err):
        return True
    if isinstance(err, _TRANSPORT_ERROR_TYPES):
        return True
    if isinstance(err, BaseExceptionGroup):
        return any(_is_transport_error(item) for item in err.exceptions)
    return False


def _is_anyio_scope_cancellation(err: BaseException) -> bool:
    """区分 anyio 的 CancelScope 取消与调用方取消。

    mcp 2.x 的 ``streamable_http_client`` 内部用 ``anyio.create_task_group``；
    握手阶段连接失败（DNS 不通、端口拒绝）时 task group 会 cancel 宿主 task，
    抛出 ``CancelledError("Cancelled via cancel scope 0x...")``。这是**传输层
    失败**的一种表现形式，不是调用方要求取消——后续必须继续走 SSE / Direct
    HTTP 降级，否则「MCP 服务暂时不可达」会变成整条接口 500。

    不能用 ``task.cancelling()`` 判断来源：anyio 内部取消与 ``task.cancel()``
    都会让计数变成 1。调用方取消若直接落在预检（``_tcp_endpoint_reachable``）
    等非 anyio 路径上，异常不带该文案，会照常冒泡；一旦取消发生在 anyio
    task group 内部，文案同样会被改写，这就是为什么「不可达」必须提前到预检
    判断——那条路径上不会产生这种无法区分来源的取消。
    """
    if not isinstance(err, asyncio.CancelledError):
        return False
    return _ANYIO_SCOPE_CANCEL_MARKER in str(err).lower()


class McpSyncGuardError(RuntimeError):
    """同步结果看起来不可信（例如远端突然返回 0 个工具），需要显式强制。"""


def _create_no_redirect_mcp_http_client(headers=None, timeout=None, auth=None):
    """``sse_client`` 的传输客户端工厂：禁跟随重定向，且必须是 **httpx2** 客户端。

    为什么是 httpx2：mcp 2.x 把客户端传输整体切到了 ``httpx2``（见
    ``mcp/shared/_httpx_utils.py`` 的 ``McpHttpClientFactory``），``sse_client()``
    会把 ``httpx2.Timeout`` 传进本工厂，再用返回的客户端发请求。若这里仍返回
    ``httpx.AsyncClient``，httpx 在 TCP 连接阶段就会把 ``httpx2.Timeout`` 当数字运算，
    抛 ``TypeError: unsupported operand type(s) for +: 'float' and 'Timeout'``；
    而该异常在 ``McpSseSession.connect()`` 里会被吞成一条 warning 并静默降级
    Direct HTTP——对只支持 SSE 的外部 MCP 服务等于工具同步/调用全部失败。
    回归用例见 ``tests/services/mcp/test_mcp_client_sse_transport.py``。

    为什么还要禁重定向：自定义 Header 可能带凭据，跟随到新 host 等于外泄；内网地址
    已按产品要求放行，但至少要保证重定向不能把请求带到未校验的地址。（httpx2 默认
    即不跟随，mcp 2.x 传输层自己也只跟随同源重定向；这里显式写死是为了不依赖默认值。）
    """
    return httpx2.AsyncClient(
        headers=headers,
        # 与 mcp SDK 默认读超时（300s）对齐：若只写 Timeout(30.0)，Streamable HTTP
        # 长耗时工具会在 30s 被底层读超时截断，覆盖掉平台 180s+ 的工具超时配置。
        timeout=timeout or httpx2.Timeout(30.0, read=300.0),
        auth=auth,
        follow_redirects=False,
    )


#: 未显式传入超时时的兜底秒数。正常链路里由 ``agent_max_toolcall_timeout`` 的
#: 请求期快照（``AgentContext.agent_max_toolcall_timeout_seconds``）覆盖；这里取
#: 与平台默认值一致的 180s，而不是曾经写死的 120s —— 后者会让长工具在进度走到
#: 一半时被静默掐断，也与平台的超时配置各说各话。
DEFAULT_MCP_TOOL_CALL_TIMEOUT = 180.0

#: ``notifications/progress`` 回调签名：``(progress, total, message)``，异步。
McpProgressCallback = Callable[[float, Optional[float], Optional[str]], Awaitable[None]]


async def _call_tool_with_progress(
    session: ClientSession,
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    progress_callback: Optional[McpProgressCallback] = None,
    timeout_seconds: Optional[float] = None,
):
    """统一的单次 ``tools/call`` 入口：透传进度回调 + 平台配置的超时。

    传了 ``progress_callback`` 时，mcp 2.x 会把一个令牌放进请求的
    ``params._meta.progressToken``，随后把远端 ``notifications/progress`` 路由给回调；
    不传则请求与升级前逐字节一致（远端不会被告知要发进度）。

    超时仍用 ``asyncio.wait_for`` 包住，但转换成本模块的 ``McpToolCallTimeout``：
    它不参与「断连重连」的判定，避免把一次超时的写操作当成断线又重发一遍。
    """
    kwargs: Dict[str, Any] = {}
    if progress_callback is not None:
        kwargs["progress_callback"] = progress_callback

    timeout = (
        timeout_seconds
        if timeout_seconds and timeout_seconds > 0
        else DEFAULT_MCP_TOOL_CALL_TIMEOUT
    )
    try:
        return await asyncio.wait_for(
            session.call_tool(tool_name, arguments, **kwargs),
            timeout=timeout,
        )
    except (httpx.ConnectTimeout, httpx2.ConnectTimeout):
        # TCP 都还没握上手：请求一定没送达，重连重试是安全的，交给上层按「传输断开」
        # 处理（_is_transport_error 也把它算传输）。翻译成 McpToolCallTimeout 会让它
        # 被当成「工具太慢」上报，也不会淘汰那条已经坏掉的会话——两处口径互相抵消。
        raise
    except (asyncio.TimeoutError, httpx.TimeoutException, httpx2.TimeoutException) as exc:
        raise McpToolCallTimeout(
            f"MCP tool '{tool_name}' timed out after {timeout:g}s"
        ) from exc


#: 按用户分池的连接（``:ctxhdr:``）用更短的空闲阈值。
#: 这类会话的数量随「在线用户 × 服务数」增长，而普通服务级会话只有一条；
#: 用同一个 300 秒会让几百条 SSE 连接常驻，网关侧并连接数容易被直接打满。
CONTEXT_SESSION_IDLE_SECONDS = 120.0


class McpSseSession:
    """Manages an MCP connection, supporting both standard SSE and Direct HTTP Post gateways"""

    #: 等 owner task 收尾的上限（秒）。owner 正常时只走一次 ``exit_stack.aclose()``，
    #: 给足余量是为了不让远端重置连接之类的抖动把 close() 变成无限等待。
    OWNER_SHUTDOWN_TIMEOUT = 30.0

    def __init__(self, server_id: str, sse_url: str, auth_headers: Optional[Dict] = None):
        self.server_id = server_id
        self.sse_url = sse_url
        self.auth_headers = auth_headers or {}
        self.session: Optional[ClientSession] = None
        self.last_used_at = time.time()
        self._lock = asyncio.Lock()
        self._init_lock = asyncio.Lock()
        self._exit_stack = None
        self.is_direct_http = False 
        self.mcp_session_id: Optional[str] = None
        self.mcp_protocol_version: Optional[str] = None
        # 传输已确定可用（含无状态 Direct HTTP：那条路径不会有 session/session_id）。
        # 没有这个状态位时 connect() 的幂等短路对无状态网关永远不成立，每次调用都会
        # 重跑「TCP 预检 + Streamable 10s + SSE 探测 5s」全套探测。
        self._transport_ready = False
        # Direct HTTP 的 initialize 握手只做一次；无状态网关不返回 session-id，
        # 原来每次调用都会重发 initialize + notifications/initialized。
        self._direct_initialized = False
        self._rpc_id_counter = 1
        self._http_client: Optional[httpx.AsyncClient] = None
        self._active_requests: int = 0
        self._active_requests_changed = asyncio.Event()
        self._active_requests_changed.set()
        # ---- 会话 owner task -------------------------------------------------
        # mcp 2.x 的传输层（``streamable_http_client`` / ``sse_client``）内部是
        # ``anyio.create_task_group()``：它把 cancel scope 压在**进入它的那个 task**
        # 的栈上，直到 ``__aexit__``。而共享会话的生命周期长于任何一次 HTTP 请求，
        # 于是两种症状都出现过：
        #   * 在请求 task 里建链、请求结束仍不关闭 → 该 task 收尾时栈顶不是自己的
        #     scope → "Attempted to exit a cancel scope that isn't the current
        #     tasks's current cancel scope"（响应已 200 发出，炸在收尾阶段）；
        #   * 换一个 task 去 aclose() → "Attempted to exit cancel scope in a
        #     different task than it was entered in"，清理被跳过、底层传输泄漏。
        # 解法只有一个：建链与关链都发生在**同一个专属 task** 里。请求线程只
        # ``await`` 就绪信号，碰不到 ``_exit_stack``。
        self._owner_task: Optional[asyncio.Task] = None
        self._owner_ready: Optional[asyncio.Event] = None
        self._owner_stop: Optional[asyncio.Event] = None
        self._owner_error: Optional[BaseException] = None
        #: 保护 owner 的启动/接管；与 ``_lock``（保护对外状态）分开放，避免
        #: 「connect 等就绪」与「close 复位状态」互相等待成环。
        self._owner_lock = asyncio.Lock()

    def get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=120.0)
        return self._http_client

    def next_rpc_id(self) -> int:
        self._rpc_id_counter += 1
        return self._rpc_id_counter

    def mark_request_start(self) -> None:
        """登记一次在途请求（SSE 与 Direct HTTP 都要登记）。

        空闲回收原来只看 ``last_used_at``，而 ``text_generate_image`` 这类工具
        一次能跑好几分钟，期间不会有新调用刷新它。SSE 路径不计在途数时，
        回收线程会在生成中途把连接关掉，调用方拿到的正是
        ``MCPError(-32000, "Connection closed")``——看起来像远端断流，
        实际是自己关的。
        """
        self._active_requests += 1
        self._active_requests_changed.clear()

    def mark_request_end(self) -> None:
        self._active_requests = max(0, self._active_requests - 1)
        if self._active_requests == 0:
            self._active_requests_changed.set()

    async def _looks_like_sse_endpoint(self) -> bool:
        """Quick probe: skip SSE when the gateway clearly speaks JSON/HTTP."""
        try:
            # 不跟随重定向：自定义 Header 可能包含凭据，跟随到新 host 等于把凭据发过去。
            # 需要重定向的服务请直接填写最终地址。
            async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
                response = await client.get(self.sse_url, headers=self.auth_headers)
            content_type = (response.headers.get("content-type") or "").lower()
            if "text/event-stream" in content_type:
                return True
            if "application/json" in content_type or "application/rpc" in content_type:
                logger.info(
                    "[MCP] Endpoint %s reports Content-Type=%s; skipping SSE probe",
                    self.server_id,
                    content_type.split(";")[0].strip() or "unknown",
                )
                return False
            # Unknown type: still try SSE for legacy gateways.
            return True
        except Exception as probe_err:
            logger.info(
                "[MCP] SSE probe skipped for %s due to %s; trying SSE anyway",
                self.server_id,
                type(probe_err).__name__,
            )
            return True

    async def _connect_streamable_http(self) -> None:
        """建立 Streamable HTTP 会话（mcp 2.x 标准传输）。

        与 SSE 的差别只在传输层：``ClientSession`` 之上完全一致，因此
        ``progress_callback`` / ``notifications`` 都能工作。
        """
        http_client = await self._exit_stack.enter_async_context(
            _create_no_redirect_mcp_http_client(headers=self.auth_headers)
        )
        read_stream, write_stream = await self._exit_stack.enter_async_context(
            streamable_http_client(
                self.sse_url,
                http_client=http_client,
                max_sse_event_size=DEFAULT_MCP_MAX_SSE_EVENT_SIZE,
            )
        )
        session = await self._exit_stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )
        await session.initialize()
        self.session = session

    @staticmethod
    def _clear_internal_cancellation() -> None:
        """清掉 anyio 留下的取消计数，否则下一个 await 会立刻再次被取消。"""
        task = asyncio.current_task()
        if task is not None:
            task.uncancel()

    async def _tcp_endpoint_reachable(self, timeout: float = 3.0) -> bool:
        """握手前先确认端点能建立 TCP 连接（只做三次握手，不发 HTTP 请求）。

        为什么需要这一步：mcp 2.x 的 ``streamable_http_client`` 在「连不上」时
        由内部 anyio task group 取消宿主 task，抛出的 CancelledError 带着
        "Cancelled via cancel scope" 文案，与调用方取消无法可靠区分。与其在
        捕获点猜测来源，不如把「网络不可达」判断提前到传输层之外——这里失败
        就直接降级 Direct HTTP，既省掉注定失败的 SSE 探测与 10 秒握手超时，
        也避免把「接口 500」当成「连接失败」。

        只做 TCP 握手，不读不写：仓库里那条「先探测 SSE 会挂成长连接」的教训
        不适用于它（GET 会挂，三次握手不会）。
        """
        parsed = urlparse(self.sse_url or "")
        host = parsed.hostname
        if not host or parsed.scheme not in ("http", "https"):
            return True
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            _reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
        except Exception as connect_err:
            logger.info(
                "[MCP] Endpoint %s (%s:%s) unreachable (%s); skipping streamable HTTP",
                self.server_id,
                host,
                port,
                type(connect_err).__name__,
            )
            return False
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
        except Exception:  # pragma: no cover - 对端先关时的清理噪音
            pass
        return True

    async def _discard_transport(self, label: str) -> None:
        """丢弃半成品传输；清理阶段的异常只告警，不能盖住真正的连接失败原因。

        降级链路上这一步与「为什么没连上」无关，清理异常必须就地吞掉，否则
        探测/降级分支会被它打断。现在它总与传输在同一个 task 里（见 ``__init__``
        的 owner 说明），仍保留兜底：半成品栈可能跨 task 退出，那种情况 anyio 抛
        ``RuntimeError: ... in a different task``。
        """
        stack, self._exit_stack = self._exit_stack, AsyncExitStack()
        self._transport_ready = False
        self._direct_initialized = False
        if stack is None:
            return
        try:
            await stack.aclose()
        except BaseException as cleanup_err:  # noqa: BLE001 - 清理阶段不挑异常类型
            if isinstance(cleanup_err, asyncio.CancelledError):
                if not _is_anyio_scope_cancellation(cleanup_err):
                    raise
                self._clear_internal_cancellation()
            logger.warning(
                "[MCP] %s cleanup failed for %s (ignored): %s",
                label,
                self.server_id,
                cleanup_err,
            )

    async def connect(self):
        """Initialize a transport; publish SSE state only after its handshake succeeds.

        对外语义不变：**握手完成后才返回**。区别在于握手本身跑到专属 owner task
        里执行（见 ``__init__`` 中 owner 字段的说明）——请求 task 只等就绪信号，
        不会把传输层的 anyio cancel scope 挂到自己身上。
        """
        async with self._owner_lock:
            if self.session or self.mcp_session_id or self._transport_ready:
                return

            owner = self._owner_task
            if owner is None or owner.done():
                self._owner_error = None
                self._owner_ready = asyncio.Event()
                self._owner_stop = asyncio.Event()
                self._owner_task = asyncio.create_task(
                    self._owner_main(),
                    name=f"mcp-session-{self.server_id}",
                )

            ready = self._owner_ready
            try:
                await ready.wait()
            except asyncio.CancelledError:
                # 调用方被取消（客户端断开、上游超时）：owner 没有别的持有者，
                # 一起收掉，别留下一条没人复用的后台连接。
                await self._abandon_owner()
                raise

            if self._owner_error is not None:
                raise self._owner_error
            # owner 被外部取消（不是本次调用）时，传输没建成却已经返回就绪：
            # 显式报错，别把一条没有传输的会话交给调用方。
            if self._owner_task is not None and self._owner_task.cancelled():
                raise RuntimeError("MCP session handshake was cancelled")

    async def _owner_main(self) -> None:
        """会话 owner：唯一被允许进入/退出传输层 anyio scope 的 task。"""
        try:
            try:
                await self._connect_transport()
            except asyncio.CancelledError:
                # 被调用方取消：唤醒等待者后退出，传输清理交给下面的 finally。
                self._owner_ready.set()
                raise
            except BaseException as exc:  # noqa: BLE001 - 失败原因原样交给等待方
                self._owner_error = exc
                logger.warning(
                    "[MCP] Session owner failed for %s: %s", self.server_id, exc
                )
                self._owner_ready.set()
                return

            self._owner_ready.set()
            # Direct HTTP 没有常驻 task group，建完就结束，不占一个空转 task；
            # 只有真正的 SSE / Streamable HTTP 传输需要 owner 陪着活到 close()。
            if not self.is_direct_http:
                stop = self._owner_stop
                if stop is not None:
                    await stop.wait()
        finally:
            # 正常退出、异常、被取消都要在 owner task 内退出传输层
            await self._teardown_transport()

    async def _abandon_owner(self) -> None:
        """取消并回收 owner（只用于 connect 自己被取消时）。"""
        owner, stop = self._owner_task, self._owner_stop
        self._owner_task = None
        self._owner_stop = None
        self._owner_ready = None
        if stop is not None:
            stop.set()
        if owner is not None and not owner.done():
            owner.cancel()
            try:
                await asyncio.gather(owner, return_exceptions=True)
            except asyncio.CancelledError:  # pragma: no cover - 再次被取消
                pass

    async def _teardown_transport(self) -> None:
        """退出传输层（含 anyio cancel scope）；只允许在 owner task 内调用。

        ``close()`` 里有兜底调用（owner 不存在或已经结束时），那种情况跨 task
        退出会被 anyio 拒绝——清理阶段的异常一律只告警，不能盖住真正的原因。
        """
        stack, self._exit_stack = self._exit_stack, None
        if stack is None:
            return
        try:
            await stack.aclose()
        except BaseException as exc:  # noqa: BLE001 - 清理阶段不挑异常类型
            if isinstance(exc, asyncio.CancelledError):
                if not _is_anyio_scope_cancellation(exc):
                    raise
                self._clear_internal_cancellation()
            logger.warning(
                "[MCP] Transport cleanup failed for %s; cached state was cleared: %s",
                self.server_id,
                exc,
            )

    async def _connect_transport(self):
        """建链主体（原 ``connect()`` 实现）；只允许在 owner task 内调用。"""
        async with self._lock:
            if self.session or self.mcp_session_id or self._transport_ready:
                return

            # Debug: Log header keys (redacted)
            header_keys = list(self.auth_headers.keys())
            logger.info(f"[MCP] Connecting to {self.server_id} at {self.sse_url}. Headers keys present: {header_keys}")
            try:
                self._exit_stack = AsyncExitStack()

                # 1. Streamable HTTP 优先：mcp 2.x 服务端（含平台自建 Echo）的默认传输，
                #    也是 HTTP 下**唯一**能收到 notifications/progress 的通道。
                #    顺序不能反：该端点对裸 GET 会挂成长连接，先探测 SSE 会白等
                #    探测超时 + 一次注定失败的 SSE 握手，最后降级成没有进度的
                #    Direct HTTP（实测每次首次调用多花十几秒）。
                #
                #    进入握手前先做 TCP 可达性预检：mcp 2.x 的 streamable 客户端
                #    在「连不上」时会 cancel 宿主 task，抛出的 CancelledError 与
                #    调用方取消无法可靠区分（anyio 会把自己文案写进异常）。把
                #    不可达摘到这条路径之外，既保住降级也保住取消语义。
                if not await self._tcp_endpoint_reachable():
                    # TCP 都建不起来时，SSE 探测与握手必然同样失败，直接降级，
                    # 不再白等 10 秒握手超时。
                    self.is_direct_http = True
                    self._transport_ready = True
                    self.last_used_at = time.time()
                    logger.info(
                        "[MCP] Switched to Direct HTTP mode for %s (endpoint unreachable)",
                        self.server_id,
                    )
                    return

                try:
                    # 用 asyncio.timeout（当前 task 内生效）而不是 create_task + wait_for：
                    # AsyncExitStack 里 enter 的 anyio cancel scope 必须由**同一个 task**
                    # 退出，跨 task 退出会抛
                    # "Attempted to exit cancel scope in a different task than it was entered in"。
                    async with asyncio.timeout(10.0):
                        await self._connect_streamable_http()
                    self.last_used_at = time.time()
                    self.is_direct_http = False
                    self._transport_ready = True
                    logger.info(f"[MCP] Streamable HTTP initialized for {self.server_id}")
                    return
                except BaseException as stream_err:  # noqa: BLE001 - 见下方分类处理
                    if isinstance(stream_err, asyncio.CancelledError):
                        # anyio task group 在握手失败时取消宿主 task：这是传输层
                        # 失败（TLS 中断、对端重置等），不是调用方取消，清掉计数
                        # 后继续降级。调用方取消若在预检阶段发生会直接冒泡，不会
                        # 走到这里。
                        if not _is_anyio_scope_cancellation(stream_err):
                            raise
                        self._clear_internal_cancellation()
                    elif not isinstance(stream_err, Exception):
                        # KeyboardInterrupt / SystemExit 等一律上抛，不参与降级。
                        raise
                    # 不在这里重置 self.session：连接发布前它本来就是 None，
                    # 多余的一次赋值会惊动「握手完成前不得发布会话」的状态观察者
                    # （见 tests/ai/tools/test_mcp_sse_state_guards.py）。
                    # 带上异常文本：只打类型名（RuntimeError）对排查毫无用处，
                    # 而这一步的失败原因直接决定「有没有进度通道」。
                    logger.warning(
                        "[MCP] Streamable HTTP unavailable for %s (%s: %s); trying SSE",
                        self.server_id,
                        type(stream_err).__name__,
                        stream_err,
                    )
                    await self._discard_transport("streamable HTTP")

                try_sse = await self._looks_like_sse_endpoint()

                # 2. Try Standard SSE Connection (only when probe suggests SSE)
                if try_sse:
                    try:
                        async def _connect_sse():
                            read_stream, write_stream = await self._exit_stack.enter_async_context(
                                sse_client(
                                    url=self.sse_url,
                                    headers=self.auth_headers,
                                    httpx_client_factory=_create_no_redirect_mcp_http_client,
                                )
                            )
                            sse_session = await self._exit_stack.enter_async_context(
                                ClientSession(read_stream, write_stream)
                            )
                            await sse_session.initialize()
                            self.session = sse_session

                        # 与上面 Streamable HTTP 同一口径：必须**在当前 task 内**建链。
                        # 之前是 create_task + wait_for，握手在子 task 里把 sse_client 的
                        # anyio cancel scope 压进宿主 self._exit_stack，之后在别的 task 里
                        # aclose() 会抛 "Attempted to exit cancel scope in a different
                        # task than it was entered in"，而 close() 只是把它记成 warning，
                        # 结果底层 sse_client 泄漏。
                        async with asyncio.timeout(10.0):
                            await _connect_sse()

                        self.last_used_at = time.time()
                        self.is_direct_http = False
                        self._transport_ready = True
                        logger.info(f"[MCP] Standard SSE initialized for {self.server_id}")
                        return
                    except Exception as sse_err:
                        # 多数网关（如 ModelScope）返回 JSON/HTTP 而非 SSE；探测失败后降级，不打堆栈。
                        self.session = None
                        self.mcp_session_id = None
                        logger.warning(
                            "[MCP] Standard SSE unavailable for %s (%s: %s); "
                            "falling back to Direct HTTP (no progress channel)",
                            self.server_id,
                            type(sse_err).__name__,
                            sse_err,
                        )
                        await self._discard_transport("SSE")

                # 2. Fallback: Direct HTTP Gateway
                self.is_direct_http = True
                self._transport_ready = True
                logger.info(f"[MCP] Switched to Direct HTTP mode for {self.server_id}")
                self.last_used_at = time.time()
                
            except Exception as e:
                logger.error(f"[MCP] Connection failed for {self.server_id}: {e}", exc_info=True)
                raise

    async def close(self):
        """关闭连接。

        传输层 ``_exit_stack``（含 anyio cancel scope）必须由建立它的 **owner
        task** 退出，原因见 ``__init__`` 里 owner 字段的说明。这里负责：复位对外
        状态、发停止信号、等 owner 收尾、关闭 Direct HTTP 客户端；owner 不存在或
        已经结束（半成品传输、调用方自己塞进来的栈）时才在调用方 task 内兜底关栈。

        整个过程持 ``_owner_lock``：并发的 ``connect()`` 要么在关闭之前完成、要么
        等关闭结束后重连，不会拿到一条正在拆除的连接。
        """
        async with self._owner_lock:
            async with self._lock:
                self.session = None
                self.mcp_session_id = None
                self._transport_ready = False
                self._direct_initialized = False
                http_client = self._http_client
                self._http_client = None

            owner, stop = self._owner_task, self._owner_stop
            self._owner_task = None
            self._owner_stop = None
            self._owner_ready = None
            self._owner_error = None

            if stop is not None:
                stop.set()
            await self._await_owner_shutdown(owner)

            # 兜底：owner 已经收过尾时这里是 no-op（_exit_stack 已被清空）。只有半成品
            # 传输、或调用方自己塞进来的栈会走到这里，跨 task 退出会被 anyio 拒绝，
            # _teardown_transport 内部只告警、不抛出。
            await self._teardown_transport()

        if http_client and not http_client.is_closed:
            if getattr(self, "_active_requests", 0) > 0:
                async def _delayed_close(c: httpx.AsyncClient):
                    try:
                        await asyncio.wait_for(
                            self._active_requests_changed.wait(),
                            timeout=120.0,
                        )
                    except asyncio.TimeoutError:
                        logger.warning(
                            "[MCP] Timed out waiting for active requests before closing %s",
                            self.server_id,
                        )
                    if not c.is_closed:
                        try:
                            await c.aclose()
                        except Exception:
                            pass
                asyncio.create_task(_delayed_close(http_client))
            else:
                try:
                    await http_client.aclose()
                except Exception as exc:
                    logger.debug("[MCP] HTTP client cleanup failed for %s: %s", self.server_id, exc)
        logger.info(f"[MCP] Session closed for {self.server_id}")

    async def _await_owner_shutdown(self, owner: Optional[asyncio.Task]) -> None:
        """等 owner task 自己收尾：退出传输层是它的职责，不能在调用方 task 里代劳。"""
        if owner is None:
            return
        if owner.done():
            # 顺手取走异常，避免 "Task exception was never retrieved" 噪音
            if not owner.cancelled():
                try:
                    owner.exception()
                except asyncio.CancelledError:  # pragma: no cover - 竞态
                    pass
            return
        try:
            await asyncio.wait_for(owner, timeout=self.OWNER_SHUTDOWN_TIMEOUT)
        except asyncio.CancelledError:
            if owner.cancelled():
                # owner 自己被取消（例如 connect 侧取消），不是调用方被取消
                return
            raise
        except asyncio.TimeoutError:
            logger.warning(
                "[MCP] Timed out waiting for session owner of %s to shut down",
                self.server_id,
            )
        except Exception as exc:  # noqa: BLE001 - 关闭失败不扩散
            logger.warning(
                "[MCP] Session owner of %s exited with error: %s", self.server_id, exc
            )

    def update_activity(self):
        self.last_used_at = time.time()

class McpClientService:
    _sessions: Dict[str, McpSseSession] = {}
    _sessions_lock = asyncio.Lock()
    _session_creation_locks: Dict[str, asyncio.Lock] = {}
    _cleanup_task: Optional[asyncio.Task] = None

    @classmethod
    async def _load_server(cls, server_id: str) -> McpServer:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(McpServer).where(McpServer.id == server_id))
            server = result.scalar_one_or_none()
            if not server:
                raise ValueError(f"MCP Server {server_id} not found")
            return server

    @classmethod
    async def get_session(
        cls,
        server_id: str,
        *,
        session_key: Optional[str] = None,
        auth_headers: Optional[Dict[str, str]] = None,
    ) -> McpSseSession:
        if not cls._cleanup_task:
            cls._cleanup_task = asyncio.create_task(cls._idle_cleanup_loop())

        cache_key = session_key or server_id
        if cache_key not in cls._sessions:
            async with cls._sessions_lock:
                creation_lock = cls._session_creation_locks.setdefault(cache_key, asyncio.Lock())
            try:
                async with creation_lock:
                    if cache_key not in cls._sessions:
                        server = await cls._load_server(server_id)
                        from app.services.mcp.url_policy import McpUrlPolicyError

                        try:
                            from app.services.mcp.outbound_host_guard import (
                                guard_mcp_outbound_url_after_dns,
                            )

                            validated_url = await guard_mcp_outbound_url_after_dns(
                                server.sse_url
                            )
                        except McpUrlPolicyError as exc:
                            raise ValueError(f"MCP 服务地址不合法: {exc}") from exc
                        headers = auth_headers
                        if headers is None:
                            # 兜底路径同样要展开 {user.xxx}：绝不能把占位符原文发给远端。
                            # 这里没有显式 user_info，交给 current_user_variables() 取当前请求上下文。
                            headers = apply_header_context_params(
                                resolve_mcp_auth_headers(server),
                                server_name=str(getattr(server, "server_name", "") or ""),
                                # 这条兜底走的是服务级共享连接池：不按用户分池，
                                # 所以也不能拿"当前上下文里那个人"的属性去展开。
                                # 取不到的上下文头一律跳过（绝不发原文）。
                                allow_context_fallback=False,
                            )
                        cls._sessions[cache_key] = McpSseSession(server_id, validated_url, headers)
            finally:
                async with cls._sessions_lock:
                    if (
                        cls._session_creation_locks.get(cache_key) is creation_lock
                        and not creation_lock.locked()
                    ):
                        cls._session_creation_locks.pop(cache_key, None)

        session = cls._sessions[cache_key]
        try:
            await session.connect()
        except Exception:
            try:
                await session.close()
            finally:
                async with cls._sessions_lock:
                    if cls._sessions.get(cache_key) is session:
                        cls._sessions.pop(cache_key, None)
            raise
        session.update_activity()
        return session

    @classmethod
    def _evict_cached_session(cls, cache_key: str, session_mgr: "McpSseSession") -> None:
        """把不可用的会话移出共享缓存（只移「还是这个对象」的那一格）。

        只移对象一致的那一格：并发的另一次调用可能已经重建了同 key 的新会话，
        无条件 ``pop`` 会把别人刚建好的连接一起丢掉。
        """
        if cls._sessions.get(cache_key) is session_mgr:
            cls._sessions.pop(cache_key, None)
            logger.warning(
                "[MCP] Evicted unusable session for %s; next call will reconnect",
                cache_key,
            )

    @staticmethod
    def _remote_tool_name(tool: Any) -> Optional[str]:
        if isinstance(tool, str):
            return tool.strip() or None
        name = tool.name if hasattr(tool, "name") else (tool.get("name") if isinstance(tool, dict) else None)
        text = str(name or "").strip()
        return text or None

    @classmethod
    def _dedupe_remote_tools(cls, tools: List[Any]) -> List[Any]:
        """按远端工具名去重并保持顺序；重复项会让同步触发唯一键冲突。"""
        result: List[Any] = []
        seen: set[str] = set()
        for tool in tools:
            name = cls._remote_tool_name(tool)
            if name is None:
                continue
            if name in seen:
                logger.warning("[MCP] Remote tool list contains duplicate name %r; keeping first", name)
                continue
            seen.add(name)
            result.append(tool)
        return result

    @classmethod
    async def _list_sse_tools(cls, session: ClientSession) -> List[Any]:
        tools: List[Any] = []
        cursor: Optional[str] = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_REMOTE_TOOL_PAGES):
            response = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
            tools.extend(list(getattr(response, "tools", None) or []))
            if len(tools) > MAX_REMOTE_TOOLS:
                raise RuntimeError(
                    f"MCP tools/list 返回超过 {MAX_REMOTE_TOOLS} 个工具，已中止同步以避免不完整结果"
                )
            raw_cursor = (
                getattr(response, "nextCursor", None)
                or getattr(response, "next_cursor", None)
            )
            # 只接受字符串 cursor：部分网关/测试替身可能返回非字符串的占位对象，
            # 直接当成“还有下一页”会触发重复 cursor 误判。
            cursor = raw_cursor if isinstance(raw_cursor, str) and raw_cursor else None
            if not cursor:
                return tools
            if cursor in seen_cursors:
                raise RuntimeError("MCP tools/list 返回了重复的 cursor，已中止同步")
            seen_cursors.add(cursor)
        raise RuntimeError(
            f"MCP tools/list 分页超过 {MAX_REMOTE_TOOL_PAGES} 页，已中止同步以避免不完整结果"
        )

    @classmethod
    async def _list_direct_http_tools(cls, session_mgr: McpSseSession) -> List[Any]:
        await cls._ensure_direct_http_initialized(session_mgr)
        tools: List[Any] = []
        cursor: Optional[str] = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_REMOTE_TOOL_PAGES):
            params = {"cursor": cursor} if cursor else {}
            res = await cls._direct_http_rpc(session_mgr, "tools/list", params)
            if isinstance(res, dict):
                tools.extend(list(res.get("tools") or []))
                raw_cursor = res.get("nextCursor") or res.get("next_cursor")
                cursor = raw_cursor if isinstance(raw_cursor, str) and raw_cursor else None
            elif isinstance(res, list):
                tools.extend(res)
                cursor = None
            else:
                break
            if len(tools) > MAX_REMOTE_TOOLS:
                raise RuntimeError(
                    f"MCP tools/list 返回超过 {MAX_REMOTE_TOOLS} 个工具，已中止同步以避免不完整结果"
                )
            if not cursor:
                return tools
            if cursor in seen_cursors:
                raise RuntimeError("MCP tools/list 返回了重复的 cursor，已中止同步")
            seen_cursors.add(cursor)
        raise RuntimeError(
            f"MCP tools/list 分页超过 {MAX_REMOTE_TOOL_PAGES} 页，已中止同步以避免不完整结果"
        )

    @classmethod
    async def list_remote_tools(
        cls,
        server_id: str,
        *,
        user_info: Optional[Dict[str, Any]] = None,
    ) -> List[Any]:
        """拉取远端全部工具（跟随 cursor 分页）。

        ``user_info`` 用于 UserContext 服务：这类服务的 tools/list 也可能要求签名，
        只带静态 Header 会被远端拒绝。签名断言是按用户签发的，必须使用短生命周期
        的临时会话，避免把某个用户的断言复用给其他请求。
        """
        ephemeral_session = False
        session_key: Optional[str] = None
        auth_headers: Optional[Dict[str, str]] = None
        is_verify_temp = server_id.startswith("verify_") and server_id in cls._sessions
        if not is_verify_temp:
            server = None
            if user_info:
                server = await cls._load_server(server_id)
            else:
                # 后台巡检（user_info=None）也需要为平台服务注入管理员绑定的全局系统凭据；
                # 仅加载失败（例如单测仅 mock get_session 未建库）时保持向后兼容，回落静态会话。
                try:
                    server = await cls._load_server(server_id)
                except Exception:  # noqa: BLE001
                    server = None

            if server is not None:
                signed_user_enabled = bool(getattr(server, "user_assertion_enabled", False))
                user_id = str((user_info or {}).get("user_id") or "").strip()
                if user_info:
                    if signed_user_enabled:
                        if not user_id:
                            raise ValueError("MCP UserContext requires an authenticated user_id")
                        auth_headers = build_mcp_headers(
                            server,
                            user_info=user_info,
                            agent_info={
                                "agent_id": "mcp-tool-sync",
                                "agent_name": "MCP 工具同步",
                            },
                        )
                        session_key = f"{server_id}:sync:user:{user_id}:{uuid.uuid4().hex}"
                        ephemeral_session = True
                    else:
                        auth_headers = apply_header_context_params(
                            resolve_mcp_auth_headers(server),
                            user_info=user_info,
                            server_name=str(getattr(server, "server_name", "") or ""),
                        )

                    mcp_denials: dict[str, str] = {}
                    mcp_used: dict[str, Any] = {}
                    auth_headers = await apply_mcp_bindings(
                        server,
                        auth_headers or {},
                        user_info=user_info,
                        denials=mcp_denials,
                        used=mcp_used,
                    )
                    if mcp_denials:
                        raise McpCredentialDeniedError(
                            str(getattr(server, "server_name", "") or server_id), mcp_denials
                        )
                    pending_refs = unresolved_credential_headers(auth_headers)
                    if pending_refs:
                        raise McpCredentialDeniedError(
                            str(getattr(server, "server_name", "") or server_id),
                            {
                                f"header:{name}": unbound_reason(auth_headers.get(name))
                                or "reference_unbound"
                                for name in pending_refs
                            },
                        )
                    if not signed_user_enabled:
                        if mcp_used.get("slots"):
                            session_key = f"{server_id}:sync:bind:{user_id or 'u'}:{uuid.uuid4().hex}"
                            ephemeral_session = True
                        else:
                            ctx_fingerprint = context_headers_fingerprint(server, auth_headers or {})
                            if ctx_fingerprint:
                                # 含 {user.xxx}：保留已展开的头，并按值指纹分池，
                                # 不能退回「共享连接池 + get_session 自己重新 resolve」。
                                session_key = f"{server_id}:ctxhdr:{ctx_fingerprint}"
                            else:
                                # 无签名且未命中动态凭据时沿用静态会话连接池
                                auth_headers = None
                                session_key = None
                elif not signed_user_enabled and getattr(server, "scope", None) == "global":
                    # 后台巡检只解析平台服务上的「全局系统凭据」。
                    #
                    # 刻意排除 ``signed_user_enabled``：开了 UserContext 签名的服务必须带
                    # 某个真实用户的断言才能连通，巡检没有操作者，硬注入凭据也照样过不了
                    # 验签。这类服务应当由调用方按「需要用户」上报（探测状态里的
                    # ``needs_user``），而不是在这里伪装成凭据解析失败。
                    # 巡检没有操作者：{user.xxx} 的 Header 在这里会被跳过（不发明文占位符），
                    # 与 definition_probe 的「结果仅供参考」标注同口径。
                    base_headers = apply_header_context_params(
                        resolve_mcp_auth_headers(server),
                        user_info=None,
                        server_name=str(getattr(server, "server_name", "") or ""),
                    )
                    mcp_denials = {}
                    mcp_used = {}
                    resolved_headers = await apply_mcp_bindings(
                        server,
                        base_headers,
                        user_info=None,
                        denials=mcp_denials,
                        used=mcp_used,
                        allow_system_global=True,
                    )
                    if mcp_denials:
                        raise McpCredentialDeniedError(
                            str(getattr(server, "server_name", "") or server_id), mcp_denials
                        )
                    pending_refs = unresolved_credential_headers(resolved_headers)
                    if pending_refs:
                        raise McpCredentialDeniedError(
                            str(getattr(server, "server_name", "") or server_id),
                            {
                                f"header:{name}": unbound_reason(resolved_headers.get(name))
                                or "reference_unbound"
                                for name in pending_refs
                            },
                        )
                    if mcp_used.get("slots"):
                        auth_headers = resolved_headers
                        session_key = f"{server_id}:probe:sys:{uuid.uuid4().hex}"
                        ephemeral_session = True

        session_mgr = await cls.get_session(
            server_id,
            session_key=session_key,
            auth_headers=auth_headers,
        )
        try:
            if not session_mgr.is_direct_http:
                session = session_mgr.session
                if session is None:
                    raise RuntimeError("MCP SSE session is unavailable")
                try:
                    return cls._dedupe_remote_tools(await cls._list_sse_tools(session))
                except Exception as exc:
                    logger.warning(
                        "[MCP] Tool listing failed for %s; reconnecting once: %s",
                        server_id,
                        exc,
                    )
                    await session_mgr.close()
                    await session_mgr.connect()
                    if session_mgr.is_direct_http:
                        return cls._dedupe_remote_tools(
                            await cls._list_direct_http_tools(session_mgr)
                        )
                    session = session_mgr.session
                    if session is None:
                        raise RuntimeError("MCP SSE session is unavailable after reconnect")
                    return cls._dedupe_remote_tools(await cls._list_sse_tools(session))
            return cls._dedupe_remote_tools(await cls._list_direct_http_tools(session_mgr))
        finally:
            if ephemeral_session:
                await session_mgr.close()
                if session_key:
                    cls._sessions.pop(session_key, None)

    @classmethod
    async def _ensure_direct_http_initialized(cls, session_mgr: McpSseSession) -> None:
        """并发安全的 Direct HTTP 初始化（带双重检查锁）。

        无状态网关不返回 ``mcp-session-id``，原来只认 ``mcp_session_id`` 的短路
        永远不成立，于是**每次调用**都要重发 ``initialize`` +
        ``notifications/initialized``。这里改用独立的握手标记。
        """
        if session_mgr.mcp_session_id or getattr(session_mgr, "_direct_initialized", False):
            return
        async with session_mgr._init_lock:
            if session_mgr.mcp_session_id or getattr(session_mgr, "_direct_initialized", False):
                return
            await cls._initialize_direct_http(session_mgr)
            session_mgr._direct_initialized = True

    @classmethod
    async def _initialize_direct_http(cls, session_mgr: McpSseSession) -> None:
        await cls._direct_http_rpc(session_mgr, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "clientInfo": {"name": "nanzi-ai-agent", "version": "1.0.0"},
        })
        await cls._direct_http_rpc(
            session_mgr,
            "notifications/initialized",
            {},
            is_notification=True,
        )

    @classmethod
    async def _recover_direct_http_session(
        cls,
        session_mgr: McpSseSession,
        stale_session_id: Optional[str],
    ) -> None:
        """Reinitialize once, while coalescing concurrent stale-session recovery."""
        async with session_mgr._lock:
            if (
                stale_session_id
                and session_mgr.mcp_session_id
                and session_mgr.mcp_session_id != stale_session_id
            ):
                return
            session_mgr.mcp_session_id = None
            # 会话被判失效时要真的重新握手，不能被「只初始化一次」的标记挡住。
            session_mgr._direct_initialized = False
            await cls._initialize_direct_http(session_mgr)
            session_mgr._direct_initialized = True

    @staticmethod
    async def _call_tool_tracked(
        session_mgr: "McpSseSession",
        session: ClientSession,
        tool_name: str,
        arguments: Dict[str, Any],
        *,
        progress_callback: Optional[McpProgressCallback] = None,
        timeout_seconds: Optional[float] = None,
    ):
        """带在途计数的单次 ``tools/call``。

        回收线程（``_sweep_idle_sessions``）只看 ``last_used_at`` 与在途计数，
        而这次调用期间不会有任何新请求刷新活跃时间。不登记的话，一次跑几分钟的
        图像生成会被自己人关掉，错误恰好伪装成远端断流（Connection closed）。
        """
        # 计数是加固手段，不是调用前提：测试替身与历史上按鸭子类型传进来的
        # 会话对象不一定带这两个方法，缺了也必须照常执行工具。
        if hasattr(session_mgr, "mark_request_start"):
            session_mgr.mark_request_start()
        try:
            return await _call_tool_with_progress(
                session,
                tool_name,
                arguments,
                progress_callback=progress_callback,
                timeout_seconds=timeout_seconds,
            )
        finally:
            if hasattr(session_mgr, "mark_request_end"):
                session_mgr.mark_request_end()

    @classmethod
    async def call_remote_tool(
        cls,
        server_id: str,
        tool_name: str,
        arguments: Dict[str, Any],
        user_info: Optional[Dict[str, Any]] = None,
        agent_info: Optional[Dict[str, Any]] = None,
        request_id: Optional[str] = None,
        private_key: Any = None,
        require_user_context: bool = False,
        progress_callback: Optional[McpProgressCallback] = None,
        timeout_seconds: Optional[float] = None,
    ) -> Any:
        session_kwargs: Dict[str, Any] = {}
        ephemeral_session = False
        session_key: Optional[str] = None
        if require_user_context or user_info or agent_info or request_id or private_key:
            server = await cls._load_server(server_id)
            if getattr(server, "enabled_status", 1) != 1:
                raise ValueError("MCP 服务已禁用，无法执行工具")
            signed_user_enabled = bool(getattr(server, "user_assertion_enabled", False))
            if signed_user_enabled and require_user_context:
                user_id = str((user_info or {}).get("user_id") or "").strip()
                if not user_id:
                    raise ValueError("MCP UserContext requires an authenticated user_id")
            auth_headers = build_mcp_headers(
                server,
                user_info=user_info,
                agent_info=agent_info,
                request_id=request_id,
                private_key=private_key,
            )
            # 凭据中心：**绑定优先，会覆盖固定的 Token**。MCP 的 fixed_token 是
            # 服务级单值（全平台共用），属于「没人绑时的默认值」；用户显式绑了
            # 自己的凭据就必须盖过它，否则绑定永远不会生效。
            mcp_denials: dict[str, str] = {}
            mcp_used: dict[str, Any] = {}
            auth_headers = await apply_mcp_bindings(
                server,
                auth_headers,
                user_info=user_info,
                denials=mcp_denials,
                used=mcp_used,
            )
            if mcp_denials:
                # 用户绑了凭据却用不了（停用/过期/场景不符）时**必须失败**，不能
                # 悄悄退回服务级 fixed_token：那样请求会成功，用户以为用的是自己的
                # 账号，实际用的是管理员的——权限边界和审计都错位了。
                raise McpCredentialDeniedError(
                    str(getattr(server, "server_name", "") or server_id), mcp_denials
                )
            pending_refs = unresolved_credential_headers(auth_headers)
            if pending_refs:
                # 兜底：注入侧没报拒绝、但值里仍留着字面量占位符。带上它去连外部
                # 服务，等于把 `${secret:...}` 原样发出去。
                raise McpCredentialDeniedError(
                    str(getattr(server, "server_name", "") or server_id),
                    {
                        f"header:{name}": unbound_reason(auth_headers.get(name))
                        or "reference_unbound"
                        for name in pending_refs
                    },
                )
            session_key = server_id
            if signed_user_enabled:
                user_id = str((user_info or {}).get("user_id") or "").strip()
                if not user_id:
                    raise ValueError("MCP UserContext requires an authenticated user_id")
                # SSE transports capture their headers when connected. A signed
                # assertion is per-call, so never reuse a session carrying an
                # older assertion or jti (for either SSE or direct HTTP).
                session_key = f"{server_id}:user:{user_id}:call:{uuid.uuid4().hex}"
                ephemeral_session = True
            elif mcp_used.get("slots"):
                # 用户绑了自己的凭据：**绝不能跨用户复用连接**。
                # 原因同上面那条，只是触发点不同——用户凭据是每次请求现解析的，
                # 而 SSE 的 Header 在建连那一刻就冻住了，`get_session` 命中缓存
                # 时直接忽略新传入的 auth_headers。共用 session_key 的结果就是
                # 第一个人的凭据被后面所有人用着；而回收只在空闲 300 秒后触发，
                # 只要调用不断，串号根本没有时间上限。
                #
                # 同一用户也按次隔离：他换过凭据值之后，旧连接不能再顶着他的
                # 身份继续发请求。
                bound_user = str(mcp_used.get("user_id") or "").strip() or "unknown"
                session_key = f"{server_id}:user:{bound_user}:bind:{uuid.uuid4().hex}"
                ephemeral_session = True
            else:
                # 出站 Header 里有 {user.xxx} 时，展开值也是**逐用户**的维度：
                # 共用服务级 session key 会把第一个用户的部门/邮箱冻在连接上发给所有人。
                # 按展开值指纹分池——属性变了指纹就变，旧连接自然被空闲回收。
                ctx_fingerprint = context_headers_fingerprint(server, auth_headers)
                if ctx_fingerprint:
                    session_key = f"{server_id}:ctxhdr:{ctx_fingerprint}"
            session_kwargs = {"session_key": session_key, "auth_headers": auth_headers}

        session_mgr = await cls.get_session(server_id, **session_kwargs)
        start_time = time.perf_counter()
        call_status = "success"
        call_error: Optional[str] = None
        call_result: Any = None
        try:
            if not session_mgr.is_direct_http:
                transport_retry = False
                try:
                    session = session_mgr.session
                    if session is None:
                        # session 已丢失但对象还挂在缓存里：先关闭，下一次调用才会重新
                        # 建连；否则会一直拿到同一个空会话。
                        await session_mgr.close()
                        raise RuntimeError("MCP SSE session is unavailable")
                    response = await cls._call_tool_tracked(
                        session_mgr,
                        session,
                        tool_name,
                        arguments,
                        progress_callback=progress_callback,
                        timeout_seconds=timeout_seconds,
                    )
                    # 先接住再返回：`finally` 里写 mcp_outbound_audit_logs 读的是
                    # call_result，直接 return 会让那边的 tool_output 恒为 None——
                    # 审计看起来「记了一条」，实际出参是空的。顺带补上 redact，
                    # 另两条出口都有，只有这里漏了。
                    call_result = cls._normalize_sse_tool_result(response, tool_name)
                    return redact_value(call_result, where=f"MCP 工具 {tool_name}")
                except Exception as e:
                    transport_broken = False
                    if not transport_retry and _is_transport_error(e):
                        transport_retry = True
                        transport_broken = True
                        original_error = e
                        try:
                            await session_mgr.close()
                            await session_mgr.connect()
                            if session_mgr.is_direct_http:
                                # 网关重连后已不再提供 SSE：本次调用改用 Direct HTTP 完成，
                                # 与 list_remote_tools 的降级口径一致，而不是让这次调用白失败。
                                logger.warning(
                                    "[MCP] SSE reconnect for %s switched to Direct HTTP; retrying '%s' over Direct HTTP",
                                    session_mgr.server_id,
                                    tool_name,
                                )
                                call_result = await cls._call_direct_http_tool(
                                    session_mgr,
                                    tool_name,
                                    arguments,
                                    timeout_seconds=timeout_seconds,
                                )
                                return redact_value(call_result, where=f"MCP 工具 {tool_name}")
                            session = session_mgr.session
                            if session is None:
                                await session_mgr.close()
                                raise RuntimeError("MCP SSE session is unavailable after reconnect")
                            response = await cls._call_tool_tracked(
                                session_mgr,
                                session,
                                tool_name,
                                arguments,
                                progress_callback=progress_callback,
                                timeout_seconds=timeout_seconds,
                            )
                            # 重连成功这条出口同样要先接住：审计的 tool_output 读的是
                            # call_result，直接 return 会让它恒为 None
                            call_result = cls._normalize_sse_tool_result(response, tool_name)
                            return redact_value(call_result, where=f"MCP 工具 {tool_name}")
                        except Exception as retry_error:
                            e = RuntimeError(
                                f"{original_error}; reconnect retry failed: {retry_error}"
                            )

                    # 远端业务失败（isError / 工具自身抛错）不影响连接；只有 transport
                    # 异常才淘汰按 server_id 共享的会话，否则一次工具报错会拆掉所有并发
                    # 用户的连接并触发重连风暴。
                    if transport_broken and not ephemeral_session:
                        await session_mgr.close()
                        # 只 close 不淘汰是不够的：``get_session`` 的幂等短路会继续把
                        # 这条已经不可用的会话发出去，下一次调用照旧失败。远端长时间
                        # 没恢复时，「关掉 + 移出缓存」才是唯一能自愈的出口。
                        cls._evict_cached_session(session_key or server_id, session_mgr)
                    raise RuntimeError(
                        redact_value(
                            f"MCP tool '{tool_name}' failed: {e}",
                            where=f"MCP 工具 {tool_name} 异常",
                        )
                    ) from e
            else:
                call_result = await cls._call_direct_http_tool(
                    session_mgr,
                    tool_name,
                    arguments,
                    timeout_seconds=timeout_seconds,
                )
                return redact_value(call_result, where=f"MCP 工具 {tool_name}")
        except TimeoutError:
            # 超时必须原样往上抛：上层靠 ``isinstance(exc, TimeoutError)`` 把它
            # 判成「工具超时」。换成别的异常类型会被记成普通失败，用户看到的是
            # 「调用异常」而不是「超时」，排查方向直接跑偏。
            call_status = "failed"
            call_error = "MCP tool call timed out"
            raise
        except asyncio.CancelledError:
            call_status = "failed"
            call_error = "MCP tool call cancelled"
            raise
        except Exception as call_exc:
            call_status = "failed"
            call_error = redact_value(str(call_exc), where=f"MCP 工具 {tool_name} 审计")
            # **就地脱敏后再抛**：这条异常会经 ``RuntimeToolError`` 回显给模型、
            # 写进轨迹，还可能被上层日志带堆栈打出来。流式调用里注入的凭据是在
            # 子 Task 的 Context 里登记的，要等父级 finally 才回收——等到那时再
            # 用 ``redact_value`` 已经抓不到原值了，所以必须在抛错现场处理。
            raise RuntimeError(f"MCP tool call failed: {call_error}") from None
        finally:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            try:
                audit_task = asyncio.create_task(
                    record_outbound_audit_log(
                        server_id=server_id,
                        tool_name=tool_name,
                        arguments=arguments,
                        user_info=user_info,
                        agent_info=agent_info,
                        request_id=request_id,
                        status=call_status,
                        latency_ms=latency_ms,
                        error_message=call_error,
                        tool_output=call_result,
                    )
                )
                # 事件循环对 Task 只持弱引用；不在集合里留强引用，极端情况下任务可能在
                # 执行前被 GC，导致这条审计丢失。
                _AUDIT_TASKS.add(audit_task)
                audit_task.add_done_callback(_AUDIT_TASKS.discard)
            except Exception as audit_dispatch_err:
                logger.warning("[MCP] Failed to dispatch outbound audit log: %s", audit_dispatch_err)

            if ephemeral_session:
                await session_mgr.close()
                if session_key:
                    cls._sessions.pop(session_key, None)

            # 调用成功说明这个服务此刻是活的、且正被业务使用——顺手探一次定义漂移。
            # 放在审计之后、任务原样 return 之前：这里 ``call_status`` 一定有值，
            # 且派发本身被 try 包住，绝不影响已经成功的调用。
            if call_status == "success":
                cls._dispatch_hot_probe(server_id, user_info)

    @staticmethod
    def _dispatch_hot_probe(server_id: str, user_info: Optional[Dict[str, Any]]) -> None:
        """调用成功后异步探测一次定义（fire-and-forget）。

        这条链路的价值在于「活跃会话」：正在被调用的服务，它的定义漂移影响面最大，
        15 分钟内被发现比等到第二天凌晨更有意义。但它绝不能影响调用本身，所以：
        独立 Task、异常全吞、Redis 去抖。
        """
        try:
            task = asyncio.create_task(_run_hot_probe(server_id, user_info))
            _HOT_PROBE_TASKS.add(task)
            task.add_done_callback(_HOT_PROBE_TASKS.discard)
        except Exception as exc:  # noqa: BLE001 - 派发失败不能影响工具调用
            logger.debug("[MCP] 热刷新探测派发失败: %s", exc)

    @staticmethod
    def _parse_sse_payload(text: str) -> Optional[Dict]:
        """从 Streamable HTTP 的 SSE 响应体中解析出 JSON-RPC payload。

        响应体形如：
            event: message
            data: {"jsonrpc":"2.0","id":3,"result":{...}}

        多行 data: 按 SSE 规范拼接；返回最后一条解析成功的 JSON-RPC 对象。
        """
        if not text:
            return None
        data_buffer: list = []
        events: list = []
        for line in text.splitlines():
            if line.startswith("data:"):
                data_buffer.append(line[len("data:"):].lstrip())
            elif line == "" and data_buffer:
                events.append("".join(data_buffer))
                data_buffer = []
        if data_buffer:
            events.append("".join(data_buffer))
        for payload in reversed(events):
            payload = payload.strip()
            if not payload:
                continue
            try:
                obj = json.loads(payload)
                if isinstance(obj, dict) and ("result" in obj or "error" in obj or "method" in obj):
                    return obj
            except json.JSONDecodeError:
                continue
        return None

    @staticmethod
    def _is_session_expired_payload(payload: Any) -> bool:
        if not isinstance(payload, dict):
            return False
        error = payload.get("error")
        candidates = [
            payload.get("Code"),
            payload.get("code"),
            payload.get("Message"),
            payload.get("message"),
        ]
        if isinstance(error, dict):
            candidates.extend([error.get("code"), error.get("message")])
        normalized = " ".join(str(value).lower() for value in candidates if value is not None)
        return any(marker in normalized for marker in (
            "sessionexpired",
            "session expired",
            "session not found",
            "unknown session",
            "invalid session",
        ))

    @classmethod
    async def _direct_http_rpc(cls, session_mgr: McpSseSession, method: str, params: Optional[Dict], is_notification: bool = False, retry_count: int = 0, timeout: Optional[float] = None) -> Any:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **session_mgr.auth_headers
        }
        request_session_id = session_mgr.mcp_session_id
        if request_session_id:
            headers["mcp-session-id"] = request_session_id
        
        rpc_id = session_mgr.next_rpc_id() if not is_notification else None
        payload = { "jsonrpc": "2.0", "method": method, "params": params or {} }
        if rpc_id is not None:
            payload["id"] = rpc_id

        logger.debug(f"[MCP-Direct] Request: {method} to {session_mgr.sse_url} | RPC ID: {rpc_id} | Headers keys: {list(headers.keys())}")
        client = session_mgr.get_http_client()
        # 同理：计数是加固手段，鸭子类型传进来的会话对象缺这两个方法时照常执行。
        if hasattr(session_mgr, "mark_request_start"):
            session_mgr.mark_request_start()
        try:
            # per-request timeout：未指定时使用 USE_CLIENT_DEFAULT（回落 client 默认 120s），
            # 严禁显式传 None——在 httpx 中 timeout=None 会彻底禁用超时导致永久挂起。
            resp = await client.post(
                session_mgr.sse_url,
                json=payload,
                headers=headers,
                timeout=timeout if timeout and timeout > 0 else httpx.USE_CLIENT_DEFAULT,
            )
            logger.info(f"[MCP-Direct] Response from {method}: HTTP {resp.status_code}")
        except httpx.TimeoutException as timeout_err:
            redacted_err = redact_value(str(timeout_err), where=f"MCP 服务 {method} 超时")
            logger.error(f"[MCP-Direct] HTTP Request timed out for {method}: {redacted_err}")
            raise McpToolCallTimeout(
                f"MCP HTTP request '{method}' timed out: {redacted_err}"
            ) from None
        except Exception as http_err:
            redacted_err = redact_value(str(http_err), where=f"MCP 服务 {method} 异常")
            logger.error(f"[MCP-Direct] HTTP Request failed for {method}: {redacted_err}")
            raise RuntimeError(
                f"MCP HTTP request failed for {method}: {redacted_err}"
            ) from None
        finally:
            if hasattr(session_mgr, "mark_request_end"):
                session_mgr.mark_request_end()

        # Capture Session ID from initialization
        if method == "initialize" and resp.status_code == 200:
            s_id = resp.headers.get("mcp-session-id")
            if not s_id:
                try:
                    try:
                        res_data = resp.json().get("result", {})
                    except json.JSONDecodeError:
                        res_data = (cls._parse_sse_payload(resp.text) or {}).get("result", {})
                    s_id = res_data.get("_experimental", {}).get("session_id") or res_data.get("session_id")
                except Exception:
                    pass
            if s_id:
                session_mgr.mcp_session_id = s_id
                logger.info(f"[MCP-Direct] Captured Session ID: {s_id}")

        # Accept all 2xx codes (200, 201, 202, 204)
        if 200 <= resp.status_code < 300:
            if resp.status_code == 204 or not resp.text:
                return None

            raw_text = resp.text
            try:
                data = resp.json()
            except json.JSONDecodeError:
                data = cls._parse_sse_payload(raw_text)
                if data is None:
                    safe_preview = redact_value(
                        raw_text, where=f"MCP 服务 {method} 非 JSON 响应"
                    )[:200]
                    logger.warning(f"[MCP-Direct] Non-JSON success response: {safe_preview}")
                    return None  # Success but not JSON (e.g. 202 Accepted)
                logger.info(f"[MCP-Direct] Parsed SSE-encoded response for {method}")

            if "result" in data:
                return data["result"]
            if is_notification:
                return None
            if "error" in data:
                if (
                    request_session_id
                    and retry_count < 1
                    and not is_notification
                    and method != "initialize"
                    and cls._is_session_expired_payload(data)
                ):
                    logger.warning(
                        "[MCP-Direct] Session invalid for %s; reinitializing before retrying %s",
                        session_mgr.server_id,
                        method,
                    )
                    await cls._recover_direct_http_session(session_mgr, request_session_id)
                    return await cls._direct_http_rpc(
                        session_mgr,
                        method,
                        params,
                        is_notification,
                        retry_count=retry_count + 1,
                        timeout=timeout,
                    )
                redacted_error = redact_value(
                    data["error"], where=f"MCP 服务 {method} RPC 错误"
                )
                logger.error(f"[MCP-Direct] RPC Error Response: {redacted_error}")
                if isinstance(redacted_error, dict):
                    raise Exception(
                        f"RPC Error {redacted_error.get('code')}: {redacted_error.get('message')}"
                    )
                raise Exception(f"RPC Error: {redacted_error}")
            return data

        error_payload = None
        try:
            error_payload = resp.json()
        except json.JSONDecodeError:
            error_payload = cls._parse_sse_payload(resp.text)
        if (
            request_session_id
            and retry_count < 1
            and not is_notification
            and method != "initialize"
            and resp.status_code in {400, 401, 404, 410}
            and cls._is_session_expired_payload(error_payload)
        ):
            logger.warning(
                "[MCP-Direct] HTTP %s invalidated session for %s; reinitializing before retrying %s",
                resp.status_code,
                session_mgr.server_id,
                method,
            )
            await cls._recover_direct_http_session(session_mgr, request_session_id)
            return await cls._direct_http_rpc(
                session_mgr,
                method,
                params,
                is_notification,
                retry_count=retry_count + 1,
                timeout=timeout,
            )

        safe_body = redact_value(resp.text, where=f"MCP 服务 {method} 错误响应")
        logger.error(f"[MCP-Direct] Error Response Body: {safe_body[:500]}")
        # 完整 body 脱敏后抛给上层；日志侧同样保留脱敏前缀，避免明文进日志。
        raise Exception(f"HTTP {resp.status_code}: {safe_body}")

    @classmethod
    async def _call_direct_http_tool(
        cls,
        session_mgr: McpSseSession,
        tool_name: str,
        arguments: Dict[str, Any],
        *,
        timeout_seconds: Optional[float] = None,
    ) -> Any:
        """Invoke one tool over the Direct HTTP gateway and normalize its result.

        Shared by the native Direct HTTP path and the SSE-to-HTTP fallback, so both
        produce identical payloads and identical error semantics. ``timeout_seconds``
        is the platform per-tool timeout (``agent_max_toolcall_timeout`` snapshot),
        applied per request so it never leaks into the shared client's defaults.
        """
        await cls._ensure_direct_http_initialized(session_mgr)
        rpc_kwargs: Dict[str, Any] = (
            {"timeout": timeout_seconds}
            if timeout_seconds and timeout_seconds > 0
            else {}
        )
        res = await cls._direct_http_rpc(session_mgr, "tools/call", {
            "name": tool_name,
            "arguments": arguments
        }, **rpc_kwargs)
        return cls._normalize_direct_http_tool_result(res, tool_name)

    @staticmethod
    def _normalize_sse_tool_result(response: Any, tool_name: str) -> Any:
        """规整 SSE/SDK tools/call 返回并统一脱敏（首次调用与重连重试共用）。"""
        where = f"MCP 工具 {tool_name}"
        text = "".join(
            getattr(item, "text", "")
            for item in (getattr(response, "content", None) or [])
        )
        if bool(getattr(response, "isError", False) or getattr(response, "is_error", False)):
            # 远端 tools/call 的错误体同样可能回显入参（含凭据槽位），
            # 脱敏后才能进模型上下文。
            raise RuntimeError(
                redact_value(text, where=f"{where} 错误响应")
                or f"MCP tool '{tool_name}' returned an error"
            )
        structured_content = getattr(response, "structuredContent", None)
        if structured_content is None:
            structured_content = getattr(response, "structured_content", None)
        if structured_content is not None:
            return redact_value(
                {
                    "success": True,
                    "content": text,
                    "structured_content": structured_content,
                },
                where=where,
            )
        return redact_value(
            text if text else {"success": True, "content": ""},
            where=where,
        )

    @staticmethod
    def _normalize_direct_http_tool_result(res: Any, tool_name: str) -> Any:
        """把 Direct HTTP 的 tools/call 结果规整成工具返回值。

        抽出来是为了能被单测覆盖：**正常返回才是主路径**，它和错误分支一样必须
        脱敏。远端会把入参（含刚注入的凭据槽位）原样回显在 content 里，
        漏掉这条等于把明文交给模型。
        """
        where = f"MCP 工具 {tool_name}"

        if isinstance(res, dict) and bool(res.get("isError") or res.get("is_error")):
            error_text = "".join(
                c.get("text", "")
                for c in res.get("content") or []
                if isinstance(c, dict) and c.get("type") == "text"
            )
            raise RuntimeError(
                redact_value(
                    error_text or str(res.get("message") or res.get("error") or ""),
                    where=f"{where} 错误响应",
                )
                or f"MCP tool '{tool_name}' returned an error"
            )

        if isinstance(res, dict) and "content" in res:
            text = "".join(
                c.get("text", "")
                for c in (res.get("content") or [])
                if isinstance(c, dict) and c.get("type") == "text"
            )
            structured_content = res.get("structuredContent")
            if structured_content is None:
                structured_content = res.get("structured_content")
            if structured_content is not None:
                return redact_value(
                    {
                        "success": True,
                        "content": text,
                        "structured_content": structured_content,
                    },
                    where=where,
                )
            return redact_value(
                text if text else {"success": True, "content": ""},
                where=where,
            )

        if res is None:
            return {"success": True, "content": ""}

        # 整个响应体串化返回，连字段边界都没有，含凭据时必然整段进模型上下文
        return redact_value(str(res), where=where)

    @classmethod
    async def sync_tools(
        cls,
        server_id: str,
        *,
        user_info: Optional[Dict[str, Any]] = None,
        force: bool = False,
    ):
        """拉取远端工具并同步缓存。

        - `user_info`：UserContext 服务的 tools/list 也需要签名时传入当前操作者；
        - `force`：远端返回 0 个工具而本地仍有可用工具时，默认拒绝应用（防止远端
          瞬时故障/权限抖动把整批工具误标为删除）；显式 force 才允许清空。
        """
        tools = await cls.list_remote_tools(server_id, user_info=user_info)
        async with AsyncSessionLocal() as db:
            # 同一服务的并发同步（创建自动同步 / 管理员手点 / 多 worker）会在插入新
            # 工具时撞 (server_id, tool_name) 唯一键；用行锁把 DB 应用段串行化。
            result = await db.execute(
                select(McpServer).where(McpServer.id == server_id).with_for_update()
            )
            server = result.scalar_one_or_none()
            if not server:
                return
            from datetime import datetime

            cached_result = await db.execute(
                select(McpToolCache).where(McpToolCache.server_id == server_id)
            )
            cached_tools = cached_result.scalars().all()
            cached_by_name = {tool.tool_name: tool for tool in cached_tools}
            cached_available = sum(1 for tool in cached_tools if getattr(tool, "is_available", True))
            remote_tool_names = set()
            stale_unpublished = 0
            remote_deleted_count = 0
            stale_arg_slots: list[str] = []

            for t in tools:
                t_name = t.name if hasattr(t, "name") else t.get("name")
                if not t_name:
                    continue
                t_desc = t.description if hasattr(t, "description") else t.get("description")
                t_schema = _tool_input_schema(t)
                if hasattr(t_schema, "model_dump"):
                    t_schema = t_schema.model_dump(mode="json")
                schema_payload = (
                    _strip_platform_schema_extensions(t_schema)
                    if isinstance(t_schema, dict)
                    else {}
                )
                annotations = getattr(t, "annotations", None)
                if annotations is None and isinstance(t, dict):
                    annotations = t.get("annotations")
                if hasattr(annotations, "model_dump"):
                    annotations = annotations.model_dump(mode="json")
                if isinstance(annotations, dict) and annotations:
                    schema_payload["x-nanzi-mcp-annotations"] = annotations
                full_name = f"{server.server_name}:{t_name}"
                remote_tool_names.add(full_name)
                existing = cached_by_name.get(full_name)
                if existing:
                    existing.is_available = True
                    existing.tool_description = t_desc
                    existing.parameter_schema = json.dumps(schema_payload)
                    # 同步即「应用」：把已确认的远端定义指纹推进到当前值。漏了这一步，
                    # 下次探测会把刚刚应用的定义再报一遍变更（库里 hash 还是旧的）。
                    existing.definition_hash = definition_fingerprint(
                        t_desc, schema_payload, annotations
                    )
                    existing.definition_changed_at = None
                    raw_creds = getattr(existing, "credential_params", None)
                    if raw_creds:
                        try:
                            old_creds = json.loads(raw_creds) if isinstance(raw_creds, str) else list(raw_creds)
                        except (ValueError, TypeError):
                            old_creds = []
                        if isinstance(old_creds, list) and old_creds:
                            props = schema_payload.get("properties")
                            new_props = {str(k) for k in props.keys()} if isinstance(props, dict) else set()
                            kept_creds = [p for p in old_creds if isinstance(p, str) and p in new_props]
                            removed_creds = [p for p in old_creds if isinstance(p, str) and p not in new_props]
                            if removed_creds:
                                existing.credential_params = (
                                    json.dumps(kept_creds, ensure_ascii=False) if kept_creds else None
                                )
                                stale_arg_slots.extend(f"arg:{t_name}:{param}" for param in removed_creds)
                    raw_ctx = getattr(existing, "context_params", None)
                    if raw_ctx:
                        try:
                            old_ctx = json.loads(raw_ctx) if isinstance(raw_ctx, str) else dict(raw_ctx)
                        except (ValueError, TypeError):
                            old_ctx = {}
                        if isinstance(old_ctx, dict) and old_ctx:
                            props = schema_payload.get("properties")
                            if isinstance(props, dict):
                                new_props = {str(k) for k in props.keys()}
                            else:
                                _meta = {"type", "required", "$schema", "properties", "description", "title"}
                                new_props = {
                                    str(k)
                                    for k, v in schema_payload.items()
                                    if isinstance(v, dict) and str(k) not in _meta
                                }
                            kept_ctx = {
                                str(k): v for k, v in old_ctx.items() if str(k) in new_props
                            }
                            if len(kept_ctx) != len(old_ctx):
                                existing.context_params = (
                                    json.dumps(kept_ctx, ensure_ascii=False) if kept_ctx else None
                                )
                else:
                    created = McpToolCache(
                        id=str(uuid.uuid4()),
                        server_id=server_id,
                        tool_name=full_name,
                        tool_description=t_desc,
                        parameter_schema=json.dumps(schema_payload),
                        is_published=False,
                        is_available=True,
                        definition_hash=definition_fingerprint(
                            t_desc, schema_payload, annotations
                        ),
                    )
                    db.add(created)
                    # 同一批远端结果即使有重复名（normally 已在 list_remote_tools 去重），
                    # 也不会再插入第二行。
                    cached_by_name[full_name] = created

            if not remote_tool_names and cached_available and not force:
                raise McpSyncGuardError(
                    f"远端返回 0 个工具，但本地仍有 {cached_available} 个可用工具；"
                    "已拒绝本次同步以避免误下线。若确认远端确实已清空，请使用强制同步。"
                )

            if stale_arg_slots:
                from app.models.secret import SecretBinding

                await db.execute(
                    delete(SecretBinding).where(
                        SecretBinding.consumer_type == "mcp_server",
                        SecretBinding.consumer_id == server_id,
                        SecretBinding.slot.in_(stale_arg_slots),
                    )
                )

            server.last_sync_at = datetime.now()
            # 本地已与远端对齐，该服务残留的 pending 变更不该再挂在待办里——否则
            # 「点一次同步」之后列表还显示「3 项待确认」，人会以为同步没生效。
            await db.execute(
                update(McpToolDefinitionChange)
                .where(
                    McpToolDefinitionChange.server_id == server_id,
                    McpToolDefinitionChange.status == "pending",
                )
                .values(status="applied", handled_at=datetime.now())
            )
            for cached_tool in cached_tools:
                if cached_tool.tool_name not in remote_tool_names and cached_tool.is_published:
                    cached_tool.is_published = False
                    stale_unpublished += 1
                if cached_tool.tool_name not in remote_tool_names:
                    if getattr(cached_tool, "is_available", True):
                        remote_deleted_count += 1
                    cached_tool.is_available = False
            await db.commit()
            try:
                from app.services.ai.tools.registry import ToolRegistry
                ToolRegistry.clear_db_tool_cache()
            except Exception:
                logger.exception("[MCP] Failed to clear runtime tool cache after sync for %s", server_id)
            return {
                "server_id": server_id,
                "remote_tool_count": len(remote_tool_names),
                "stale_unpublished": stale_unpublished,
                "remote_deleted_count": remote_deleted_count,
            }

    @classmethod
    async def evict_session(cls, server_id: str) -> None:
        """显式关闭并移除特定 server_id 的所有缓存会话"""
        to_evict = []
        for key, session in list(cls._sessions.items()):
            if key == server_id or key.startswith(f"{server_id}:"):
                to_evict.append((key, session))
        for key, session in to_evict:
            try:
                await session.close()
            except Exception as exc:
                logger.warning("[MCP] Failed to close session %s during eviction: %s", key, exc)
            cls._sessions.pop(key, None)

    @classmethod
    async def _sweep_idle_sessions(cls, idle_seconds: float = 300.0) -> int:
        """回收一轮空闲会话，返回成功关闭的数量。

        每一格会话单独兜异常：一条连接关不掉不能连累整轮回收，更不能让它留在
        缓存里继续被复用。传输层由会话自己的 owner task 退出（见
        ``McpSseSession`` 的 owner 说明），所以正常情况下关闭是干净的。
        """
        now = time.time()
        expired: list[tuple[str, "McpSseSession"]] = []
        for sid, session in list(cls._sessions.items()):
            # 不能再用「有没有 session/session_id」当条件：无状态 Direct HTTP
            # 网关两者都为空，那样这条会话永远不会被回收。进行中的请求仍然跳过，
            # 否则会把正在用的传输关掉（SSE 长任务现在也会登记在途数）。
            if getattr(session, "_active_requests", 0) > 0:
                continue
            threshold = (
                min(idle_seconds, CONTEXT_SESSION_IDLE_SECONDS)
                if ":ctxhdr:" in str(sid)
                else idle_seconds
            )
            if now - session.last_used_at > threshold:
                expired.append((sid, session))

        closed = 0
        for sid, session in expired:
            try:
                await session.close()
                closed += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单条会话的清理失败不扩散
                logger.warning("[MCP] Idle close failed for %s; evicting anyway: %s", sid, exc)
            finally:
                # 关不掉也要移出缓存：留在里面等于「永远复用一条坏连接」。
                if cls._sessions.get(sid) is session:
                    cls._sessions.pop(sid, None)
        return closed

    @classmethod
    async def _idle_cleanup_loop(cls):
        while True:
            await asyncio.sleep(60)
            try:
                await cls._sweep_idle_sessions()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 回收循环必须活得比故障久
                # 循环一挂，死会话就再也没人淘汰，只能等进程重启——比丢一轮更糟。
                logger.warning("[MCP] Idle cleanup sweep failed; continuing: %s", exc)

    @classmethod
    async def shutdown(cls):
        if cls._cleanup_task: cls._cleanup_task.cancel()
        for session in cls._sessions.values(): await session.close()
