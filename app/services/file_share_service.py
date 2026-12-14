"""工作区文件在线分享服务。

与会话分享（``conversation_share_service``）共用同一套访问控制约定，能复用的都复用，
不重新发明：

- 访问密码：``generate_secret`` / ``normalize_secret`` / ``encrypt_secret`` / ``verify_secret``
- 有效期：``resolve_expires_at``（预设档位 + 自定义）
- 解锁令牌与限流：``issue_access_token`` / ``verify_access_token`` /
  ``assert_unlock_allowed`` / ``register_unlock_failure`` / ``clear_unlock_failures``
- 可达性推导：``derive_share_status`` / ``is_share_reachable``

文件分享独有的只有四件事：

1. **路径冻结**：存 ``(workspace_key, rel_path)`` 而不是绝对路径，工作区根目录配置变了也
   还能找回文件；
2. **内容指纹**：创建时算 sha256，每次下载前重新算，对不上就拒绝——这是「不复制文件也能
   保证分享内容不被悄悄换掉」的全部依据；
3. **下载流**：不是返回 JSON，而是 ``FileResponse``，所以安全边界必须比会话分享更硬：
   只认分享记录里的路径，**不接受任何来自请求的路径参数**；
4. **内容模式与访客展示**（2026-12-10 新增）：``content_mode`` 决定上面第 2 条是否生效
   （``live`` 跳过指纹比对），``viewer_options`` 决定访客页能看到什么。两条都只改「内容
   与展示」，**不改权限**：归属复核、密码、有效期、作废在两种模式下逐字节相同。

``content_mode`` 与 ``viewer_options`` 的裁剪/判定**只允许写在本文件里**
（``_resolve_shared_file_path`` / ``build_download_meta``）。预览、文本、下载三条访客通路
必须同源，任何一条端点各自开局部分支，都会立刻出现「预览能看到、下载却报错」这种
一戳就破的差异。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import os
import posixpath
import re
import secrets
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.file_share import FileShare
from app.services import conversation_share_service as conv_share
from app.utils.static_asset_mime import is_blocked_asset_path, is_static_asset_name

logger = logging.getLogger(__name__)

#: 分享链接 ID 的随机字节数，与会话分享保持一致（token_urlsafe(18) → 24 字符）
SHARE_ID_BYTES = 18

#: 单文件分享上限：超大的文件做哈希要读全量，1 GB 级会明显拖慢创建请求
MAX_SHARE_FILE_BYTES = 512 * 1024 * 1024

#: 站点同目录单个静态资源大小上限（50 MB）：防目录内超大文件被免鉴权 `/site/` 反复拉取打满带宽/IO
MAX_SITE_ASSET_BYTES = 50 * 1024 * 1024

#: 进程内快照入口指纹轻量缓存：键为 `(abs_path, st_ino, st_mtime_ns, st_size)`，仅缓存校验通过的摘要。
#: 解决「一次页面加载几十个静态资源时，每个资源都要校验入口快照是否已变更，但又不想重复做 N 次整文件 SHA-256」的问题。
_SNAPSHOT_FINGERPRINT_CACHE: Dict[Tuple[str, int, int, int], str] = {}
_SNAPSHOT_FINGERPRINT_CACHE_MAX = 256

#: 哈希分块大小
_HASH_CHUNK = 1024 * 1024

#: 文件名长度上限（展示用，落库列宽 255）
FILE_NAME_MAX_LENGTH = 255

#: 在线预览时最大读取的文本字节数：超过这个量级在浏览器里渲染只会卡死，
#: 与其假装能预览，不如直接告诉访客「文件太大，请下载」。
MAX_PREVIEW_TEXT_BYTES = 2 * 1024 * 1024

#: 可在线渲染的图片扩展名。**不含 svg**：svg 能内嵌脚本，直接访问网址时会以应用同源
#: 执行，所以它单独走 ``image``（用 <img> 展示时脚本不执行）而不是文本路径。
IMAGE_EXTENSIONS: Tuple[str, ...] = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif",
)

#: 可在页内当作文本渲染的扩展名
TEXT_EXTENSIONS: Tuple[str, ...] = (
    ".md", ".markdown", ".txt", ".log", ".csv", ".tsv", ".json", ".yaml", ".yml",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".sh", ".sql", ".ini",
    ".toml", ".conf", ".xml", ".css",
)

#: html 的沙箱响应头。
#:
#: 这三行是「分享出去的 HTML 可以在页内直接跑，但拿不到平台身份」的全部依据：
#: - ``sandbox`` 让文档处于**不透明源**（opaque origin）：读不到 cookie/localStorage、
#:   跨域请求被 CORS 拦、无法导航顶层窗口；
#: - 给 ``allow-scripts`` 是必须的（否则生成的图表/交互全废），但**绝不能**同时给
#:   ``allow-same-origin``——二者并存等于没有沙箱；
#: - 放在**响应头**而不是只靠外层 ``<iframe sandbox>``：访客把 iframe 的 src 复制到
#:   地址栏直接打开时，iframe 属性就绕过了，响应头里的 sandbox 仍然生效。
HTML_SANDBOX_CSP = (
    "sandbox allow-scripts allow-forms; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'self'; "
    "default-src 'unsafe-inline' 'unsafe-eval' data: blob: https: http:; "
    "img-src data: blob: https: http:; "
    "media-src data: blob: https: http:"
)

#: svg 只当图片看待，因此连脚本都不给
SVG_SANDBOX_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'" 

#: 内容模式：``snapshot`` 冻结指纹（历史语义，默认），``live`` 跟随源文件最新内容。
CONTENT_MODES: Tuple[str, ...] = ("snapshot", "live")

#: 访客页展示项的默认值，即「标准页」：7 个开关里只有 ``allow_download`` 默认开着。
#:
#: 为什么默认值写在代码里而不是列默认值：整组只以 dict 形态读写，判真值的地方也在这里，
#: 库里的 ``NULL`` 一律解释成本 dict。分散到「列默认 + 代码默认」两处，迟早出现
#: 「库里存了半截、代码按另一半补」的口径分裂。
#:
#: 与水印（``watermark_enabled``）刻意分开：水印保护的是**分享人**，这组开关保护的是
#: 「别暴露平台与我是谁」，所以「纯净页」开满这些开关也**不动水印**。
DEFAULT_VIEWER_OPTIONS: Dict[str, bool] = {
    "hide_owner": False,
    "hide_brand": False,
    "hide_name": False,
    "hide_meta": False,
    "hide_expiry": False,
    "allow_download": True,
    "header_folded": False,
}


# ---------------------------------------------------------------------------
# 异常：对外语义与会话分享保持一致
# ---------------------------------------------------------------------------


class FileShareNotFoundError(Exception):
    """链接不存在 / 已作废 / 已过期——对外统一 404，不区分原因。"""


class FileShareAccessDeniedError(Exception):
    """密钥模式未解锁，或令牌无效。"""


class FileShareRateLimitedError(Exception):
    """同一 IP 在窗口内连续试错太多次。"""


class FileShareTargetError(Exception):
    """要分享的文件本身有问题：不存在、越权、超大、已变更。"""


class FileShareConflictError(Exception):
    """所有者操作与当前状态冲突：分享已失效、文件过大无法重新冻结等（对外 409）。

    与 ``FileShareTargetError`` 分开，是因为后者在**访客**端点映射 410（"这版内容没了"），
    而这里的两种情形只可能出现在所有者侧，且访客根本走不到——混用会让状态码语义
    在两个方向上互相污染。
    """


class FileShareSiteError(FileShareTargetError):
    """同目录站点资源不可用（目录链含软链 / 越界 / 不是静态资源）。

    刻意继承 ``FileShareTargetError``：端点对外的状态码与「文件已不存在」一致（404），
    访客不该从错误文案里推理出服务器目录结构。
    """


class FileShareDownloadDisabledError(Exception):
    """分享人关掉了下载（``viewer_options.allow_download = false``）。

    刻意**不**复用 ``FileShareTargetError``：后者在端点上映射 410（「文件已更新 / 已不
    存在」，语义是链接指向的这版内容没了），而「未开放下载」是**权限**语义，必须回 403。
    混用会让访客把「分享人不想给下载」误读成「链接坏了，得找对方重发」。
    """


# ---------------------------------------------------------------------------
# 纯函数：路径、指纹、媒体类型
# ---------------------------------------------------------------------------


def generate_share_id() -> str:
    """生成对外链接 ID：与会话分享同规格。"""
    return secrets.token_urlsafe(SHARE_ID_BYTES)


def normalize_rel_path(raw: str) -> str:
    """把任意形态的路径归一成「相对用户工作区根」的相对路径。

    规则：去掉前导分隔符，折叠重复分隔符，拒绝 ``..`` 与盘符——分享记录一旦被写进
    ``..``，下载侧无论怎么校验都在替攻击者做遍历，干脆在入口就断掉。
    """
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        raise FileShareTargetError("路径为空")
    if text.startswith("/"):
        raise FileShareTargetError("只接受相对路径")
    parts: List[str] = []
    for segment in text.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise FileShareTargetError("路径不允许包含 ..")
        if ":" in segment:
            # 盘符或 NTFS 备用数据流，都不该出现在工作区文件名里
            raise FileShareTargetError("路径包含非法字符")
        parts.append(segment)
    if not parts:
        raise FileShareTargetError("路径为空")
    return "/".join(parts)


def split_workspace_path(rel_from_root: str) -> Tuple[str, str]:
    """把「相对工作区根的路径」拆成 ``(workspace_key, rel_path)``。

    ``rel_from_root`` 形如 ``admin__1/docs/报表.xlsx``：第一段是用户目录名，其余是文件。
    """
    normalized = normalize_rel_path(rel_from_root)
    head, _, tail = normalized.partition("/")
    if not tail:
        raise FileShareTargetError("路径必须位于用户目录内")
    return head, tail


#: 工作区目录名形如 `user_name__user_id`：**第二段必须是数字**。
#
# 历史写法是 `^(?:.+__.+|\d+)$`，两个分支都会误判：`design__v2`（第二段不是 id）
# 与 `2025`（普通年份目录）都被当成「别人的工作区」，于是 `2024/report.pdf`、
# `design__v2/a.md` 这类**自己的**相对路径直接 400「只能分享本人工作区」
# （review P1 复核）。
#
# 纯数字分支直接去掉：它无法与年份/编号目录区分，而安全并不依赖它 ——
# 首段真是别人的纯 id 工作区时，后面 `assert_share_path_belongs_to_owner(…)`
# 仍会拒绝（首段 != 本人 key），只是文案从「只能分享本人工作区」变成「文件不存在」。
_WORKSPACE_KEY_LIKE_RE = re.compile(r"^.+__\d+$")


def _looks_like_workspace_key(segment: str) -> bool:
    """判断某段目录名**形态上**是不是工作区目录名（不做任何文件系统探测）。"""
    return bool(_WORKSPACE_KEY_LIKE_RE.match(str(segment or "")))


def assert_share_path_belongs_to_owner(workspace_key: str, owner_key: str) -> None:
    """分享只能落在**本人**工作区目录下。

    为什么光校验「在 workspace_root 之内」不够：``workspace_root`` 是**所有用户**工作区的
    共同父目录（``data/agent_workspaces/``），里面的 ``owner__1``、``owner__2`` 是并列的。
    只做前缀校验时，两种入参都能指向别人的文件：

    - 绝对路径 ``/data/agent_workspaces/other__2/docs/a.xlsx``；
    - 相对路径 ``other__2/docs/a.xlsx``（首段目录存在时不会被补成本人目录名）。

    结果是任何登录用户只要知道路径，就能把他人文件做成**公开可访问**的分享链接，
    而且分享人还会被记成他自己。

    管理员持有 ``admin_all`` 的**浏览**范围，但浏览不等于可以生成公开链接：
    要分享他人/公共内容，走「复制到我的工作区再分享」这条既有路径。

    用严格相等而不是前缀比较：``admin__1`` 与 ``admin__10``、``admin__1x`` 是不同用户。
    """
    if not owner_key:
        raise FileShareTargetError("无法确定分享人")
    if workspace_key != owner_key:
        raise FileShareTargetError("只能分享本人工作区内的文件")


def compute_sha256(abs_path: str) -> str:
    """分块计算文件内容指纹：大文件也不会一次性读进内存。"""
    digest = hashlib.sha256()
    with open(abs_path, "rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def guess_mime_type(file_name: str, file_ext: str) -> str:
    """按扩展名推断媒体类型，未知一律 octet-stream（浏览器会当下载处理）。"""
    guessed, _ = mimetypes.guess_type(file_name)
    if guessed:
        return guessed
    if file_ext in (".md", ".txt", ".log", ".csv", ".json", ".yaml", ".yml"):
        # 文本类统一带 charset，否则浏览器会把中文按 latin-1 显示成乱码
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


def is_site_share_eligible(
    rel_path: Optional[str],
    *,
    preview_kind: str,
    access_mode: Optional[str] = None,
) -> bool:
    """判断该分享是否允许开启「整站同目录资源」(`/site/` 或加密态 `/site-t/{token}/`)。

    必须同时满足两条安全边界：
    1. 仅限 HTML 分享；
    2. 入口文件必须位于**非工作区根目录**的子目录中（如 `demo/index.html`）：
       若入口直接放在工作区根目录（如 `report.html`），`dirname` 就是整个个人工作区，
       开放站点模式会把用户全部子目录内的文件暴露给访客。

    注：加密（`secret`）分享在解锁后通过路径段令牌 `/site-t/{token}/` 访问同目录资源，
    相对引用不会丢令牌，且同样受根目录、白名单、软链与冲突分享检查约束。
    """
    _ = access_mode
    if preview_kind != "html":
        return False
    cleaned = str(rel_path or "").replace("\\", "/").strip("/")
    if not cleaned:
        return False
    norm = posixpath.normpath(cleaned)
    if norm.startswith("..") or "/.." in norm:
        return False
    parent = posixpath.dirname(norm)
    return bool(parent and parent != ".")


def classify_preview_kind(file_ext: str, mime_type: str) -> str:
    """决定访客打开链接后怎么呈现：``html`` / ``svg`` / ``image`` / ``pdf`` / ``text`` / ``download``。

    这个判断只放在后端一处，前端读 ``preview_kind`` 即可——两边各写一套「哪些算文本」，
    迟早出现「列表说能看、打开是下载」。

    ``svg`` 与 ``html`` 分开：两者都可能是「能执行脚本的文档」，但呈现方式不同
    （svg 用 ``<img>`` 时脚本不执行，html 必须进沙箱 iframe）。
    """
    ext = (file_ext or "").lower()
    mime = (mime_type or "").lower()
    if ext in (".html", ".htm") or mime.startswith("text/html"):
        return "html"
    if ext == ".svg" or mime.startswith("image/svg"):
        return "svg"
    if ext in IMAGE_EXTENSIONS or mime.startswith("image/"):
        return "image"
    if ext == ".pdf" or mime == "application/pdf":
        return "pdf"
    if ext in TEXT_EXTENSIONS or mime.startswith("text/"):
        return "text"
    return "download"


def resolve_share_abs_path(*, workspace_root: str, workspace_key: str, rel_path: str) -> Optional[str]:
    """由分享记录还原绝对路径，并再次确认它没跑出该用户的工作区目录。

    分享记录是可信的（创建时校验过），但磁盘状态会变：目录可能被换成符号链接。
    因此这里用 ``realpath`` 复核一次，越界即视为文件不可用。
    """
    user_root = os.path.realpath(os.path.join(workspace_root, workspace_key))
    candidate = os.path.realpath(os.path.join(user_root, rel_path.replace("/", os.sep)))
    if not candidate.startswith(user_root + os.sep):
        return None
    return candidate


def normalize_content_mode(raw: Any) -> str:
    """把任意来源的内容模式归一成 ``snapshot`` / ``live``。

    非法值一律落到 ``snapshot``：后台改库、老版本前端漏传、未来新增第三种模式，都不会
    变成「既不冻结也不跟随」的第三态。默认快照同时也是**安全方向**——它至少保证
    访客看到的还是创建时那一版内容。
    """
    value = str(raw or "").strip().lower()
    return value if value in CONTENT_MODES else "snapshot"


def normalize_viewer_options(raw: Any) -> Dict[str, bool]:
    """把库里的 ``viewer_options``（或接口入参）归一成完整的 7 项布尔。

    容错口径：
    - ``None`` / 非 dict（历史 ``NULL``、手工改库写成字符串）→ 全部默认；
    - 缺键 → 该项取默认值；
    - 值不是 ``bool`` → 该项取默认值，**不猜**（``"false"`` 到底算不算假？猜错在
      ``allow_download`` 上就是把不该放出去的放出，不如按默认）；
    - 未知键 → 丢弃（以后新增开关时，老代码读新数据不会把不认识的键带进响应）。

    归一后一定是 7 个键齐全的 dict，这也是 ``build_download_meta`` 里 ``viewer_ui``
    可以直接下发它、前端不必再补默认值的依据。
    """
    options = dict(DEFAULT_VIEWER_OPTIONS)
    if not isinstance(raw, dict):
        return options
    for key, default in DEFAULT_VIEWER_OPTIONS.items():
        value = raw.get(key, default)
        options[key] = value if isinstance(value, bool) else default
    return options


def build_download_meta(row: FileShare, *, live_size: Optional[int] = None) -> Dict[str, Any]:
    """访客页面/接口共用的一份文件元信息：不含任何磁盘路径。

    ``live_size`` 是**磁盘当前**大小，只有 ``content_mode == "live"`` 时才用得上：
    实时模式下 ``row.file_size`` 只是创建时的基线，拿它当「当前大小」发出去，
    访客会看到改了半天的报表还写着三天前的字节数。

    裁剪顺序固定为「**先算真实值、再按 viewer_options 裁剪**」。反过来写（先按
    ``hide_meta`` 置 0 再替换成实时值）会在实时模式下把库里冻结的旧大小当成当前大小
    发出去，属于「看起来修了、其实错了」的典型。

    ``viewer_ui`` 下发归一后的**完整 7 项布尔**，而不是只丢两个纯前端项：裁剪虽然在
    后端做，但前端仍要知道「哪一项被藏了」才能正确渲染——否则 ``hide_expiry`` 导致的
    ``expires_at=None`` 会被渲染成「永久有效」（把 7 天有效期说成永久，比不隐藏更糟），
    ``hide_meta`` 也只能靠 ``file_size==0 && !mime_type`` 反推。
    **「哪些开关被打开」本身不是秘密**（页面上少了哪块访客一眼就能看到），真正必须
    留在后端的是那些**原始值**：``owner_display`` / ``file_name`` / ``file_size`` /
    ``mime_type`` / ``expires_at`` 在该藏的时候一定已经置空或换掉了。
    """
    content_mode = normalize_content_mode(getattr(row, "content_mode", None))
    options = normalize_viewer_options(getattr(row, "viewer_options", None))

    raw_watermark = getattr(row, "watermark_enabled", None)
    watermark_enabled = True if raw_watermark is None else bool(raw_watermark)

    # 先算真实值
    file_size = int(row.file_size or 0)
    if content_mode == "live" and live_size is not None:
        file_size = int(live_size)
    file_name = str(row.file_name or "")
    file_ext = row.file_ext or ""
    mime_type = row.mime_type or ""
    owner_display = row.owner_username or ""
    expires_at = row.expires_at.isoformat() if row.expires_at else None
    # preview_kind 必须在裁剪 mime_type 之前算：它决定访客页用什么控件渲染，
    # 与「要不要告诉访客这是什么类型」是两件事。
    preview_kind = classify_preview_kind(file_ext, mime_type)

    # 再裁剪
    if options["hide_owner"]:
        owner_display = ""
    if options["hide_name"]:
        # 保留扩展名：访客仍需要知道「点开是表格还是图片」，藏掉的是原文件名本身
        file_name = f"共享文件{file_ext}"
    if options["hide_meta"]:
        # 只藏「大小」这一个展示值。**mime_type 不能跟着清空**：
        # 它是 `/raw` 响应 `Content-Type` 的唯一来源，清掉之后端点只能回落
        # `application/octet-stream`，而所有访客响应都带 `nosniff`——结果是 HTML / PDF
        # 的 iframe 内联预览直接不渲染（图片在 Firefox 下会裂图）。
        # 「纯净页」预设恰好是 hide_meta + 不允许下载，两者叠加会让访客**完全看不到内容**。
        #
        # 不泄露：`mime_type` 是 `file_ext` 的函数，而 `file_ext` 按设计必须保留
        # （前端靠它决定用 Markdown 渲染器还是表格），所以 mime 没有带来任何额外信息。
        # 「展示用的类型」由前端读 `viewer_ui.hide_meta` 自己决定要不要画（`kindLabel`）。
        file_size = 0
    if options["hide_expiry"]:
        # 只藏展示值：status / 过期判定仍由 derive_share_status 按真实 expires_at 算，
        # 所以「藏了有效期」不会让已过期的链接重新变得可访问。
        expires_at = None

    return {
        "share_id": row.share_id,
        "file_name": file_name,
        "file_ext": file_ext,
        "file_size": file_size,
        "mime_type": mime_type,
        "access_mode": row.access_mode,
        "watermark_enabled": watermark_enabled,
        "status": conv_share.derive_share_status(row),
        "expires_at": expires_at,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "owner_display": owner_display,
        "view_count": int(row.view_count or 0),
        "download_count": int(row.download_count or 0),
        # 访客页据此决定渲染方式，不在前端重复一套扩展名清单
        "preview_kind": preview_kind,
        # 是否允许走 `/site/` 整站同目录预览（仅非工作区根目录 + 非加密 + HTML 为 True）
        "site_preview_enabled": is_site_share_eligible(
            getattr(row, "rel_path", None),
            preview_kind=preview_kind,
            access_mode=row.access_mode,
        ),
        # 实时/快照：前端据此切换「只读快照 · 冻结于 xxx」与「内容跟随源文件更新」，
        # 不让前端靠猜（猜错就是把实时分享说成快照，或者反过来）
        "content_mode": content_mode,
        # 访客页的渲染开关，7 项齐全（见函数说明：藏了什么不是秘密，原值才是）
        "viewer_ui": options,
    }


def assert_download_allowed(row: FileShare) -> None:
    """``allow_download = false`` 时拒绝下载。

    只拦**下载**这一个动作，预览（``/raw``）与文本（``/text``）照常：
    分享人关的是「把文件存到本地」，不是「不许看」——在线预览仍是这类分享的主要用途。
    局限也写在明处：raw 预览会把原始字节发给浏览器，截图另存为拦不住，这是产品口径，
    不是漏洞。

    放在 service 而不是端点上，是为了让「下载闸门只有一处」与 ``_authorize`` /
    ``_resolve_shared_file_path`` 同源，端点侧只做异常到状态码的映射。
    """
    options = normalize_viewer_options(getattr(row, "viewer_options", None))
    if not options["allow_download"]:
        raise FileShareDownloadDisabledError("该分享未开放下载")


# ---------------------------------------------------------------------------
# 业务层
# ---------------------------------------------------------------------------


def _is_within(root: str, child: str) -> bool:
    root_real = os.path.realpath(str(root or "")).rstrip(os.sep)
    if not root_real:
        # root 是 `/` 时 rstrip 会把前缀吃成空串，任何绝对路径都会「命中」——直接拒绝
        return False
    child_real = os.path.realpath(str(child or ""))
    return child_real == root_real or child_real.startswith(root_real + os.sep)


def resolve_site_asset_path(target_abs: str, rel_path: str) -> str:
    """把「站点相对路径」解析成本次分享可见的磁盘文件（纯函数，不碰数据库）。

    ``rel_path`` 为空表示分享入口文件本身；其余必须落在**入口文件所在目录**的子树内，
    且是白名单内的静态资源（css/js/json/图片/字体/wasm/svg/其它 html）。

    两条硬约束：

    1. **目录链上不允许软链**：授权与归属复核都发生在分享创建那一刻，serve 时若跟着软链
       走，分享人就能把「自己的目录」换成指向他人工作区的链接，把一次性分享变成任意读。
       这与画布目录预览踩过的坑是同一个，判定方式也一样（realpath 必须等于字面路径）。
    2. **只认白名单扩展名**：分享一个 HTML 不该顺带把同目录的 ``.env`` / ``README.md`` /
       压缩包变成公开资源；``.secret.css`` 这类「点文件 + 资源扩展名」在名字层再挡一次。
    """
    target_abs = os.path.normpath(str(target_abs or ""))
    if not target_abs:
        raise FileShareSiteError("分享目标为空")
    # 入口路径来自 `resolve_share_abs_path`，**已经 realpath 过**且归属复核通过；这里把它
    # 所在的真实目录当根。不要再要求「字面路径 == realpath」：`/var -> /private/var` 这类
    # 系统级软链（macOS 临时目录、某些挂载）会让整条站点预览 404，而它并不带来任何安全收益
    # ——目录被人换成软链时，上游的 realpath 归属复核会先把整条分享判为不可用。
    root = os.path.dirname(target_abs)
    real_root = os.path.realpath(root)

    rel = str(rel_path or "").replace("\\", "/").strip("/")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in rel):
        raise FileShareSiteError("非法路径")
    # `.` 是浏览器/手写 URL 里常见的自引用（`./css/x.css`），归一掉即可；`..` 一律拒绝。
    segments = [segment for segment in rel.split("/") if segment and segment != "."]
    if any(segment == ".." for segment in segments):
        raise FileShareSiteError("非法路径")
    # 用**归一后的段**判保留项：`./css/x.css` 里的 `.` 是自引用，不是点文件
    if is_blocked_asset_path("/".join(segments)):
        raise FileShareSiteError("非法路径")
    if not segments:
        return target_abs

    candidate = os.path.normpath(os.path.join(real_root, *segments))
    if not _is_within(real_root, candidate):
        raise FileShareSiteError("路径越界")
    real_file = os.path.realpath(candidate)
    # **任何**软链都拒绝，不只是「逃出 root」的：
    #   `style.css -> .env` 能绕过扩展名白名单（请求名是 .css，读到的是 .env）；
    #   `assets -> .trash` 能绕过保留项黑名单（黑名单只看请求串）。
    # 反过来，没有软链时 realpath 与字面路径必然相等，这一条不会误伤正常资源。
    if real_file != candidate:
        raise FileShareSiteError("资源路径包含软链")
    if not _is_within(real_root, real_file):
        raise FileShareSiteError("路径越界")
    if not os.path.isfile(real_file):
        raise FileShareSiteError("资源不存在")
    if not is_static_asset_name(segments[-1]):
        raise FileShareSiteError("不是可分发的静态资源")
    # 保留项再按**真实相对路径**判一次（防御未来引入的不经 realpath 的分支）
    if is_blocked_asset_path(os.path.relpath(real_file, real_root).replace(os.sep, "/")):
        raise FileShareSiteError("非法路径")
    return real_file


async def _resolve_shared_file_path(
    db: AsyncSession,
    *,
    row: FileShare,
    verify_fingerprint: bool = True,
    use_fingerprint_cache: bool = False,
) -> Tuple[str, int]:
    """把分享记录还原成磁盘路径；文件已变更/被删一律抛出目标异常。

    返回 ``(绝对路径, 磁盘当前字节数)``。第二个值只服务 ``live`` 模式的 meta（访客看到的
    大小要跟着磁盘走），为什么把它挂在这里而不是另开一个 ``probe`` 函数：三条访客通路
    都要走本函数，一次 stat 顺手带走比「resolve 一遍、再 stat 一遍」少一半系统调用，
    也不可能出现「校验时是这一版、meta 里是另一版」的窗口。

    ``content_mode`` 分支是本期唯一新增的安全边界改动，两个分支的差别只有一处：

    - ``snapshot``：size 或 sha256 对不上 → ``文件已更新，请重新分享``（改造前逐字节相同）；
    - ``live``：**跳过** size / sha256 比较，实时性本来就是它的目的。

    ``realpath`` 归属复核与 ``isfile`` 检查**两种模式都照做**：实时跟随的是内容，
    不是「谁能看」。源文件被移出工作区（含换成指向外部的符号链接）时，``live`` 一样
    失效——否则「改成实时模式」就成了绕过归属校验的开关。
    """
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    workspace_root = await resolve_workspace_root(ensure_exists=False)
    abs_path = resolve_share_abs_path(
        workspace_root=workspace_root,
        workspace_key=row.workspace_key,
        rel_path=row.rel_path,
    )
    if not abs_path or not os.path.isfile(abs_path):
        raise FileShareTargetError("文件已不存在")
    try:
        st = os.stat(abs_path)
        size = st.st_size
    except OSError as exc:
        raise FileShareTargetError("文件无法读取") from exc
    if normalize_content_mode(getattr(row, "content_mode", None)) == "live":
        return abs_path, size
    if not verify_fingerprint:
        return abs_path, size
    if row.file_size and size != int(row.file_size):
        raise FileShareTargetError("文件已更新，请重新分享")
    if row.content_sha256:
        cache_key = (abs_path, st.st_ino, st.st_mtime_ns, size)
        digest: Optional[str] = (
            _SNAPSHOT_FINGERPRINT_CACHE.get(cache_key) if use_fingerprint_cache else None
        )
        if digest is None:
            try:
                digest = await asyncio.to_thread(compute_sha256, abs_path)
            except OSError as exc:
                raise FileShareTargetError("文件无法读取") from exc
        if digest != row.content_sha256:
            raise FileShareTargetError("文件已更新，请重新分享")
        if use_fingerprint_cache and cache_key not in _SNAPSHOT_FINGERPRINT_CACHE:
            if len(_SNAPSHOT_FINGERPRINT_CACHE) >= _SNAPSHOT_FINGERPRINT_CACHE_MAX:
                _SNAPSHOT_FINGERPRINT_CACHE.clear()
            _SNAPSHOT_FINGERPRINT_CACHE[cache_key] = digest
    return abs_path, size


async def _artifact_storage_path(
    db: AsyncSession,
    *,
    user_id: str,
    artifact_id: str,
) -> str:
    """按产物 ID 找回它在工作区里的真实路径。

    生成类产物（图片、导出件）落盘在 ``<user_key>/generated/`` 下，但工具交给模型/前端的
    只有 ``download_url``（带 artifact_id + token），路径本身从没出过后端。前端因此把它
    判成「未落盘」，分享入口置灰——文件其实早就在工作区里了。这里让后端自己认 ID，
    既补上这段链路，也不必把服务器路径暴露给浏览器。

    归属不符与不存在报同一句话：不能拿 artifact_id 试探别人的产物。
    """
    from app.models.artifact import AiArtifact

    artifact_key = str(artifact_id or "").strip()
    if not artifact_key:
        raise FileShareTargetError("产物 ID 为空")

    try:
        owner_id = int(user_id)
    except (TypeError, ValueError) as exc:
        raise FileShareTargetError("无法确定分享人") from exc

    result = await db.execute(
        select(AiArtifact.storage_path).where(
            AiArtifact.id == artifact_key,
            AiArtifact.owner_user_id == owner_id,
        )
    )
    storage_path = result.scalar_one_or_none()
    if not storage_path:
        raise FileShareTargetError("产物不存在或不属于当前用户")
    return str(storage_path)


def _describe_file(abs_path: str) -> Tuple[str, str, str]:
    """按绝对路径算出落库用的 ``(file_name, file_ext, mime_type)``。

    抽出来是因为两处都要算：创建分享，以及「live → snapshot」切回快照时按**此刻内容**
    重新冻结。两处各写一遍的话，扩展名截断（``VARCHAR(32)``）这类细节迟早只在一处生效，
    表现是「同一个文件，新建的分享和切过模式的分享在库里长得不一样」。
    """
    file_name = os.path.basename(abs_path)[:FILE_NAME_MAX_LENGTH]
    file_ext = os.path.splitext(file_name)[1].lower()
    # 列宽 VARCHAR(32)：超长扩展名（如 `.verylong...`）落库会直接 500。
    # 这类文件本来也进不了预览分类，按「没有扩展名」处理即可。
    if len(file_ext) > 32:
        file_ext = ""
    return file_name, file_ext, guess_mime_type(file_name, file_ext)


async def create_share(
    db: AsyncSession,
    *,
    user_info: Dict[str, Any],
    raw_path: Optional[str] = None,
    access_mode: str = "secret",
    secret: Optional[str] = None,
    expiry: Optional[Dict[str, Any]] = None,
    artifact_id: Optional[str] = None,
    watermark_enabled: bool = True,
    content_mode: str = "snapshot",
    viewer_options: Optional[Dict[str, Any]] = None,
) -> FileShare:
    """创建一条文件分享。

    ``raw_path`` 允许两种形态，都会落到同一个 ``(workspace_key, rel_path)``：

    - 绝对路径，且必须位于工作区根之内；
    - 相对工作区根的路径，如 ``admin__1/docs/报表.xlsx`` 或 ``docs/报表.xlsx``（后者按
      当前用户的目录名补齐）。

    ``artifact_id`` 是另一条入口：生成类产物由前端只拿到 ``download_url``，后端按 ID 反查
    ``ai_artifacts.storage_path`` 得到同一个绝对路径，后面走完全相同的校验。两者给其一即可。

    ``content_mode`` / ``viewer_options`` 缺省即「标准页的快照分享」，与改造前的行为完全
    一致（历史调用方不传这两个参数也照常工作）。

    **两种模式都照常算并落库 ``file_size`` 与 ``content_sha256``**：``snapshot`` 拿它做
    冻结判定；``live`` 只把它当「创建时基线」。这样切模式两个方向都不会遇到空指纹——
    ``live → snapshot`` 需要重算覆盖，``snapshot → live → snapshot`` 也不会因为中间态
    没存过指纹而丢掉可比对的依据。
    """
    from app.services.ai.runtime.agentscope.workspace import (
        extract_workspace_identity,
        resolve_workspace_root,
        resolve_workspace_user_key,
    )

    workspace_root = await resolve_workspace_root(ensure_exists=False)
    user_id = str((user_info or {}).get("user_id") or (user_info or {}).get("id") or "").strip()
    if not user_id:
        raise FileShareTargetError("无法确定分享人")

    raw_text = str(raw_path or "").strip().replace("\\", "/")
    if artifact_id:
        # 产物形态：前端只有 download_url，路径由后端自己查
        raw_text = await _artifact_storage_path(db, user_id=user_id, artifact_id=artifact_id)
    elif not raw_text:
        raise FileShareTargetError("路径为空")

    # 本人工作区目录名：两种路径形态都要用它做归属校验，所以先算出来
    resolved_id, resolved_name = extract_workspace_identity(
        user_id=user_id,
        user_name=str((user_info or {}).get("username") or (user_info or {}).get("user_name") or "") or None,
        user_info=user_info,
    )
    owner_key = resolve_workspace_user_key(
        user_id=resolved_id,
        user_name=resolved_name,
    )

    if os.path.isabs(raw_text):
        real_root = os.path.realpath(workspace_root)
        real_target = os.path.realpath(raw_text)
        # 团队空间一期不支持链接分享（规格 §3 / §7）：它的授权是目录级、可撤销的，
        # 分享链接一旦发出去就绕过了目录授权。给一条能指导用户下一步的文案，
        # 而不是落到下面「文件不在工作区目录内」这种看不懂的报错。
        from app.utils.fs_access import is_team_fs_path

        if is_team_fs_path(real_target):
            raise FileShareTargetError("团队空间暂不支持链接分享，可先复制到我的目录")
        if not real_target.startswith(real_root + os.sep):
            raise FileShareTargetError("文件不在工作区目录内")
        rel_from_root = os.path.relpath(real_target, real_root).replace(os.sep, "/")
    else:
        rel_from_root = normalize_rel_path(raw_text)
        # 前端可能只给「相对用户目录」的路径（如 docs/报表.xlsx 或根目录下的 report.pdf），
        # 只要不是以已有用户目录名开头，就补齐当前用户的工作区目录名。
        if "/" not in rel_from_root:
            if rel_from_root == owner_key:
                raise FileShareTargetError("路径必须指向文件")
            rel_from_root = f"{owner_key}/{rel_from_root}"
        else:
            first_seg = rel_from_root.split("/")[0]
            if first_seg != owner_key:
                # 首段形如别人的 workspace_key（`name__id` 或纯 id）时直接拒绝：
                # 过去用 `os.path.isdir()` 判断「是不是某个用户目录」，等于把
                # 「这个 key 是否存在」开放给任何登录用户枚举（review P3#2）。
                # 改成纯形态判断，既不碰文件系统，也给得出可行动的文案。
                if _looks_like_workspace_key(first_seg):
                    raise FileShareTargetError("只能分享本人工作区内的文件")
                rel_from_root = f"{owner_key}/{rel_from_root}"

    workspace_key, rel_path = split_workspace_path(rel_from_root)
    # 过了「在 workspace_root 之内」还不够：root 是所有用户的共同父目录
    assert_share_path_belongs_to_owner(workspace_key, owner_key)

    abs_path = resolve_share_abs_path(
        workspace_root=workspace_root,
        workspace_key=workspace_key,
        rel_path=rel_path,
    )
    if not abs_path or not os.path.isfile(abs_path):
        raise FileShareTargetError("文件不存在")

    file_size = os.path.getsize(abs_path)
    if file_size <= 0:
        raise FileShareTargetError("空文件无需分享")
    if file_size > MAX_SHARE_FILE_BYTES:
        raise FileShareTargetError("文件过大，暂不支持分享")

    file_name, file_ext, mime_type = _describe_file(abs_path)

    mode = "public" if str(access_mode or "").strip().lower() == "public" else "secret"
    plaintext_secret: Optional[str] = None
    if mode == "secret":
        plaintext_secret = conv_share.normalize_secret(secret) if secret else conv_share.generate_secret()

    content_sha256 = await asyncio.to_thread(compute_sha256, abs_path)

    row = FileShare(
        share_id=generate_share_id(),
        owner_user_id=user_id,
        owner_username=str((user_info or {}).get("username") or (user_info or {}).get("user_name") or "") or None,
        workspace_key=workspace_key,
        rel_path=rel_path,
        file_name=file_name,
        file_ext=file_ext or None,
        file_size=file_size,
        content_sha256=content_sha256,
        mime_type=mime_type,
        access_mode=mode,
        watermark_enabled=bool(watermark_enabled),
        secret_cipher=(
            conv_share.encrypt_secret(plaintext_secret) if plaintext_secret else None
        ),
        expires_at=conv_share.resolve_expires_at(expiry),
        status="active",
        # 归一后再落库：库里只存「7 项齐全的 dict」，读侧不必再区分 NULL / 缺键 /
        # 存了未知键三种历史形态（``NULL`` 仍按全部默认解释，历史行不受影响）。
        content_mode=normalize_content_mode(content_mode),
        viewer_options=normalize_viewer_options(viewer_options),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    # 明文密码只在创建响应里回一次，之后只有密文；调用方拿它去展示「复制分享信息」
    row.__dict__["plaintext_secret"] = plaintext_secret
    return row


async def list_shares(
    db: AsyncSession,
    *,
    user_id: str,
    include_revoked: bool = False,
    rel_path: Optional[str] = None,
) -> List[FileShare]:
    """我分享出去的文件，按创建时间倒序；``rel_path`` 给定时只返回该文件的链接。

    ``rel_path`` 是「相对分享人工作区根」的路径（``docs/报表.xlsx``，不含 ``workspace_key``），
    与所有者接口 ``_serialize`` 里下发的是同一个值。分享弹窗打开时靠它只取**这个文件**的
    链接，不必拉全量再在前端筛——这是列表态能秒开的前提。

    **只按本人过滤这一条永远不会松**：``rel_path`` 只是附加条件，``owner_user_id`` 恒在
    where 里。少了它，知道别人一条路径就等于能列出别人的分享链接。
    路径先过 ``normalize_rel_path``：既挡住 ``..`` 这类写法，也让 ``./docs/a.xlsx`` 与
    ``docs/a.xlsx`` 命中同一行（否则前端换个写法就查不到自己的链接）。
    """
    stmt = select(FileShare).where(FileShare.owner_user_id == str(user_id))
    if not include_revoked:
        stmt = stmt.where(FileShare.status == "active")
    # `is not None` 而不是真值判断：空串必须走 `normalize_rel_path` 抛「路径为空」→ 400。
    # 用真值判断会让 `?rel_path=` 静默跳过这个条件，把**全部**链接当成「这个文件的链接」
    # 返回给弹窗的列表态——用户会看到别的文件的链接挂在这个文件名下。
    if rel_path is not None:
        stmt = stmt.where(FileShare.rel_path == normalize_rel_path(rel_path))
    stmt = stmt.order_by(FileShare.created_at.desc(), FileShare.id.desc())
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows)


def _looks_changed(row: FileShare, info: "os.stat_result") -> bool:
    """``size`` 变了、或 ``mtime`` 晚于分享创建时刻，就认为源文件动过。

    ``created_at`` 统一折成 naive 再比：库里读出来的可能是 naive（MySQL DATETIME）
    也可能是 aware（PG timestamptz），而 ``fromtimestamp`` 恒为 naive local，
    不折一次就会抛 ``TypeError``。
    """
    if int(row.file_size or 0) != int(info.st_size):
        return True
    created = conv_share._to_naive(row.created_at) if row.created_at is not None else None
    if created is None:
        return False
    return datetime.fromtimestamp(info.st_mtime) > created


async def mark_source_state(
    db: AsyncSession,
    rows: List[FileShare],
) -> Dict[str, Dict[str, bool]]:
    """给列表每行算「源文件变了没 / 还在不在」，返回 ``{share_id: {...}}``。

    只服务 UI 提示（列表与抽屉上打「源文件已更新」「源文件已不存在」），
    **不做安全边界**：真正的拦截在访客侧 ``resolve_download`` 的 size + sha256 比对里。
    这个分工是刻意的——列表要快，所以每条只 ``stat`` 一次，不逐条读全量哈希
    （单用户几十条链接，每条都算 sha256 会让弹窗明显变慢）；宁可多标一条
    （点进去发现其实没变），也不要让用户以为旧链接还能用。

    判定口径：
    - ``source_missing``：``stat`` 失败，或目标不是普通文件（目录 / 已被换掉）；
    - ``source_changed``：``size`` 与库里的 ``file_size`` 不同，或 ``mtime`` 晚于
      ``created_at``。

    ``live`` 模式也照此判定：``file_size`` 是「创建时基线」，与当前不一致就是「源文件
    已经动过」，这正是列表上要提示的信息。

    时间口径：``created_at`` 是 MySQL ``DATETIME`` 读出的 **naive local**，所以
    ``mtime`` 也用 ``datetime.fromtimestamp``（同样是 naive local）再比。混用
    ``utcfromtimestamp`` 会让东八区的每一行都晚 8 小时，全部误判成「已更新」。

    ``db`` 当前不参与判定，保留是为了与其它 service 函数同形（也留出「将来按 owner
    批量探测」时不必改签名的余地）。
    """
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    workspace_root = await resolve_workspace_root(ensure_exists=False)
    result: Dict[str, Dict[str, bool]] = {}
    for row in rows:
        state = {"source_changed": False, "source_missing": False}
        abs_path = resolve_share_abs_path(
            workspace_root=workspace_root,
            workspace_key=row.workspace_key,
            rel_path=row.rel_path,
        )
        if not abs_path or not os.path.isfile(abs_path):
            state["source_missing"] = True
        else:
            try:
                info = os.stat(abs_path)
            except OSError:
                # 刚从 isfile 通过就被删掉（列表页与磁盘同时变化）也算不存在
                state["source_missing"] = True
            else:
                try:
                    state["source_changed"] = _looks_changed(row, info)
                except (TypeError, ValueError, OverflowError):
                    # 这段只服务 UI 提示，绝不该让所有者列表 500。已知会踩的两处：
                    # ① 某些数据库/驱动把 `created_at` 读成 aware datetime，与 naive 的
                    #    `fromtimestamp` 相减抛 TypeError（仓库里已有 `_to_naive` 先例）；
                    # ② 文件系统 mtime 越界时 `fromtimestamp` 抛 ValueError/OverflowError。
                    # 两者都退化成「标不出来」——比整个列表报错好。
                    state["source_changed"] = False
        result[str(row.share_id)] = state
    return result


async def get_share(db: AsyncSession, share_id: str) -> Optional[FileShare]:
    """按 share_id 取记录；不存在返回 None。

    **取到后必须逐字符比对**：MySQL 默认 collation 大小写不敏感，`WHERE share_id = 'AbC'`
    会命中 `abc` 那一行——错误大小写也能打开别人的分享，而解锁限流 key 按请求串计数，
    轮换大小写即可绕过密码防爆破（review C7；数据库侧另有 V229 迁移）。
    """
    wanted = str(share_id or "")
    if not wanted:
        return None
    row = (
        await db.execute(select(FileShare).where(FileShare.share_id == wanted))
    ).scalars().first()
    if row is None or str(row.share_id) != wanted:
        return None
    return row


async def _require_reachable(db: AsyncSession, share_id: str) -> FileShare:
    """访客通路的统一闸门：存在 + 未作废/未过期 + 分享人账号仍启用（review H9）。"""
    row = await get_share(db, share_id)
    if row is None or not conv_share.is_share_reachable(row):
        raise FileShareNotFoundError(share_id)
    if not await conv_share.is_owner_active(db, row.owner_user_id):
        raise FileShareNotFoundError(share_id)
    return row


async def revoke_share(db: AsyncSession, *, user_id: str, share_id: str) -> bool:
    """作废我的某条分享；不是本人的返回 False（调用方按 404 处理，避免探测）。"""
    row = await get_share(db, share_id)
    if row is None or str(row.owner_user_id) != str(user_id):
        return False
    if str(row.status) == "revoked":
        return True
    row.status = "revoked"
    row.revoked_at = datetime.now()
    await db.commit()
    return True


async def update_content_mode(
    db: AsyncSession,
    *,
    user_id: str,
    share_id: str,
    content_mode: str,
) -> FileShare:
    """切换一条分享的内容模式（只有分享人本人能切）。

    不是本人与不存在一律 ``FileShareNotFoundError``（对外 404）：能区分「不存在」与
    「不是你的」就等于把 share_id 的归属开放给任何登录用户探测。

    两个方向的语义不对称，这是有意的：

    - ``snapshot → live``：只改字段。指纹作为「创建时基线」留着，将来做「内容更新于 xx」
      的提示（本期不做）不用重新算；
    - ``live → snapshot``：**以此刻内容重新冻结**——重算并覆盖 ``file_size`` /
      ``content_sha256`` / ``file_name`` / ``file_ext`` / ``mime_type``。链接不变，
      但从这一刻起源文件再改就又失效了。文件已不在时抛 ``FileShareTargetError``
      （端点映射 409）：既冻不出新指纹，也不该悄悄造一条永远打不开的快照。

    幂等：模式已经是目标值时直接返回，不重算也不落库——避免「连点两下切回快照」把
    刚算好的指纹再算一遍（大文件上这是几秒的等待）。
    """
    row = await get_share(db, share_id)
    if row is None or str(row.owner_user_id) != str(user_id):
        raise FileShareNotFoundError(share_id)

    # 已作废/已过期的链接不再允许切换：它已经不可达，切模式只会让所有者以为「改好了」，
    # 而访客那边照样打不开。回 409 让界面给出「先重新分享」的动作。
    if str(row.status) != "active":
        raise FileShareConflictError("该分享已失效，请重新分享后再设置内容模式")

    target = normalize_content_mode(content_mode)
    if target == normalize_content_mode(getattr(row, "content_mode", None)):
        return row

    if target == "live":
        row.content_mode = "live"
        await db.commit()
        await db.refresh(row)
        return row

    # live → snapshot：此刻这一版就是新的冻结依据
    try:
        abs_path, file_size = await _resolve_shared_file_path(db, row=row)
    except FileShareTargetError as exc:
        # 分享人视角的文案：他下一步要做的是「切回快照」，而「文件已不存在」是访客语义，
        # 单看这句他不知道跟切模式有什么关系。文件读不出来（权限/磁盘）也归到这里——
        # 两种情况下「以此刻内容冻结」都做不到，下一步动作也是一样的。
        raise FileShareTargetError("文件已不存在，无法切回快照") from exc
    # 实时模式下文件可以长到很大；切回快照要读全量算哈希，超限时必须先拦，
    # 否则这个请求会跑十几秒再超时（`create_share` 有同样的上限，口径保持一致）。
    if file_size > MAX_SHARE_FILE_BYTES:
        raise FileShareConflictError("文件过大，无法切回快照（可在原文件上重试或直接重新分享）")
    file_name, file_ext, mime_type = _describe_file(abs_path)
    try:
        digest = await asyncio.to_thread(compute_sha256, abs_path)
    except OSError as exc:
        raise FileShareTargetError("文件无法读取") from exc
    row.file_size = file_size
    row.content_sha256 = digest
    row.file_name = file_name
    row.file_ext = file_ext or None
    row.mime_type = mime_type
    row.content_mode = "snapshot"
    await db.commit()
    await db.refresh(row)
    return row


async def publish_public_meta(
    db: AsyncSession,
    share_id: str,
    *,
    viewer_user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """访客页首屏：文件名、大小、有效期；**不含磁盘路径**，因此不计数。

    ``live`` 分享会顺手 stat 一次拿当前大小：首屏要是还发「创建时的大小」，访客就得
    先点下载才能看到真实字节数，而「实时」两个字在首屏就已经在承诺内容是最新的了。
    这一步**不改变可达性判定**——文件被删/被移走时首屏照旧 200（页面自己提示），
    「文件已不存在」的拦截仍然只在真正取文件的三条通路上。
    """
    row = await _require_reachable(db, share_id)
    live_size: Optional[int] = None
    if normalize_content_mode(getattr(row, "content_mode", None)) == "live":
        live_size = await _probe_live_size(row=row)
    meta = build_download_meta(row, live_size=live_size)
    is_owner = bool(viewer_user_id) and str(viewer_user_id) == str(row.owner_user_id)
    meta["is_owner"] = is_owner
    # 分享人本人免密码打开自己的加密 HTML 站点时，沙箱 iframe（无 allow-same-origin）
    # 发子资源请求不会携带同源 Cookie；顺带为已验明身份的本人签发一枚短期 site_token 走 `/site-t/{token}/`。
    if is_owner and str(row.access_mode or "") == "secret" and meta.get("site_preview_enabled"):
        site_token, _ = conv_share.issue_access_token(
            row.share_id, row.expires_at, scope="file"
        )
        meta["site_token"] = site_token
    return meta


async def _probe_live_size(*, row: FileShare) -> Optional[int]:
    """尽力拿一次磁盘当前大小；拿不到（文件已不在 / stat 失败）返回 ``None``。

    与 ``_resolve_shared_file_path`` 的区别是**不抛异常、不比对**：这里只服务首屏的
    展示值，不是安全边界。文件不可用时让 meta 回落到库里的基线大小即可，
    不该因为「文件没了」把首屏也变成错误页。
    """
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    workspace_root = await resolve_workspace_root(ensure_exists=False)
    abs_path = resolve_share_abs_path(
        workspace_root=workspace_root,
        workspace_key=row.workspace_key,
        rel_path=row.rel_path,
    )
    if not abs_path or not os.path.isfile(abs_path):
        # 必须是**普通文件**：``resolve_share_abs_path`` 已做过 realpath 归属复核，但路径
        # 被换成同名目录时 ``stat`` 仍然成功，会把目录的 ``st_size``（4096 之类的块大小）
        # 当成文件大小发给访客。``mark_source_state`` 用同样的口径判 ``source_missing``。
        return None
    try:
        return os.stat(abs_path).st_size
    except OSError:
        return None


async def unlock_share(
    db: AsyncSession, *, share_id: str, secret: str, client_ip: str
) -> Tuple[str, int]:
    """校验访问密码并签发短期令牌：返回 ``(token, expires_in_seconds)``。"""
    row = await _require_reachable(db, share_id)
    if row.access_mode != "secret":
        raise ValueError("public share does not need unlocking")

    # 限流 key 一律用**库里的** share_id：用请求串会让大小写轮换自动换桶（review C7）。
    canonical_id = str(row.share_id)
    try:
        await conv_share.assert_unlock_allowed(canonical_id, client_ip)
    except conv_share.ShareRateLimitedError as exc:
        raise FileShareRateLimitedError(str(exc)) from exc
    if not conv_share.verify_secret(row.secret_cipher or "", secret):
        await conv_share.register_unlock_failure(canonical_id, client_ip)
        raise FileShareAccessDeniedError("invalid secret")

    await conv_share.clear_unlock_failures(canonical_id, client_ip)
    return conv_share.issue_access_token(row.share_id, row.expires_at, scope="file")


async def _authorize(
    db: AsyncSession,
    *,
    share_id: str,
    token: Optional[str],
    viewer_user_id: Optional[str],
) -> FileShare:
    """三条访客通路（预览 / 文本 / 下载）共用的一套可达性与令牌校验。

    抽出来是为了不让「下载校验严、预览校验松」这种差一处的漏洞出现：
    只要有一条路漏了令牌检查，设了密码的分享就等于没设。
    """
    row = await _require_reachable(db, share_id)

    is_owner = bool(viewer_user_id) and str(viewer_user_id) == str(row.owner_user_id)
    if row.access_mode == "secret" and not is_owner:
        if not token or not conv_share.verify_access_token(token, row.share_id, scope="file"):
            raise FileShareAccessDeniedError("token required")
    return row


async def _bump_view(db: AsyncSession, *, row: FileShare) -> None:
    """在线预览计数 +1（与下载计数分开：看了一眼和存走了不是一回事）。"""
    await db.execute(
        update(FileShare)
        .where(FileShare.id == row.id)
        .values(view_count=FileShare.view_count + 1, last_viewed_at=datetime.now())
    )
    await db.commit()


async def resolve_inline(
    db: AsyncSession,
    *,
    share_id: str,
    token: Optional[str],
    viewer_user_id: Optional[str],
    count: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    """在线预览取文件：返回 ``(绝对路径, 元信息)``，默认给预览计数 +1。

    与 ``resolve_download`` 的区别只有计数语义与响应头（inline vs attachment）；
    路径解析、指纹复核完全相同——预览不能成为比下载更宽松的入口。

    两处刻意的差异（都是产品口径，不是漏写）：

    - **不调** ``assert_download_allowed``：``allow_download=false`` 关的是「存到本地」，
      在线预览仍要能用，否则这类分享就只剩一句「未开放下载」，等于把链接变废；
    - 不豁免 ``hide_*`` 裁剪：预览页拿到的是同一份 meta，藏了的原值一样不下发。
    """
    row = await _authorize(db, share_id=share_id, token=token, viewer_user_id=viewer_user_id)
    abs_path, live_size = await _resolve_shared_file_path(db, row=row)
    meta = build_download_meta(row, live_size=live_size)
    if count:
        await _bump_view(db, row=row)
    return abs_path, meta


async def _has_conflicting_share(
    db: AsyncSession,
    *,
    row: FileShare,
    rel_path: str,
) -> bool:
    """同目录资源是否被**另一条**分享单独管着（且那条分享不是「公开且可达」）。

    为什么需要：`/site/` 只对入口那条分享做授权，之后按磁盘路径放行整个目录子树。
    如果分享人同时把同目录的 `secret.html` 分享成「加密 + 有有效期」，`/site/secret.html`
    会绕过那条分享的密码与有效期——这正是「我明明单独保护了这个文件」被打破的地方。

    反过来说，另一条分享若是**公开且可达**，本就人人可读，不必拦。
    查询按 owner 过滤即可：单用户分享记录只有几十条（表上刻意没建 rel_path 索引，
    见 `app/models/file_share.py` 的 `__table_args__` 说明）。
    """
    stmt = select(FileShare).where(
        FileShare.owner_user_id == row.owner_user_id,
        FileShare.workspace_key == row.workspace_key,
        FileShare.id != row.id,
    )
    try:
        rows = (await db.execute(stmt)).scalars().all()
    except Exception:  # noqa: BLE001 - 查询失败按「有冲突」保守处理：宁可少服务一个资源
        logger.warning("[file-share] 同目录分享冲突检查失败，按拒绝处理", exc_info=True)
        return True
    # 路径比较放在 Python 里做：SQL 等值比较在「大小写不敏感的文件系统」或
    # NFC/NFD 不同的中文名上会漏判，而漏判的后果正是「加密分享被 /site/ 绕过」。
    def _norm_share_rel(value: Any) -> str:
        cleaned = str(value or "").replace("\\", "/").strip("/")
        norm = posixpath.normpath(cleaned) if cleaned else ""
        return unicodedata.normalize("NFC", norm).casefold()

    target = _norm_share_rel(rel_path)
    for other in rows:
        other_rel = _norm_share_rel(getattr(other, "rel_path", ""))
        if other_rel != target:
            continue
        if not conv_share.is_share_reachable(other):
            return True
        if str(getattr(other, "access_mode", "")) == "secret":
            return True
    return False


async def resolve_site_asset(
    db: AsyncSession,
    *,
    share_id: str,
    rel_path: str,
    token: Optional[str],
    viewer_user_id: Optional[str],
    count: bool = False,
) -> Tuple[str, Dict[str, Any], str]:
    """同目录站点资源：返回 ``(绝对路径, 元信息, 入口目录真实路径)``。

    与 ``resolve_inline`` 的差别：

    - **只有入口计一次浏览**（``count=True``，由端点按 ``rel_path`` 是否为空决定）：
      一次页面打开会有几十个资源请求，按请求计数会把浏览量灌成假数据；而完全不计又会让
      HTML 分享的浏览量永远停在 0（``/raw`` 时代的语义是「打开一次 = 一次预览」）；
    - 只对 ``preview_kind == "html"`` 的分享开放：其它类型没有「同目录资源」语义，
      开放了只会多一条替代下载的旁路。
    """
    row = await _authorize(
        db, share_id=share_id, token=token, viewer_user_id=viewer_user_id
    )
    # 先校验是否具备整站分享资格（仅限非工作区根目录 + 非加密 + HTML），不满足直接拒绝
    meta_preview_kind = classify_preview_kind(row.file_ext or "", row.mime_type or "")
    if meta_preview_kind != "html":
        raise FileShareSiteError("该分享不是 HTML，不提供同目录资源")
    if not is_site_share_eligible(
        getattr(row, "rel_path", None),
        preview_kind=meta_preview_kind,
        access_mode=row.access_mode,
    ):
        raise FileShareSiteError("该分享未开启整站同目录预览（仅非工作区根目录的 HTML 支持）")

    # 无论入口还是子资源都校验快照指纹（利用 (ino, mtime_ns, size) 轻量缓存，避免 50 倍重复哈希，
    # 同时堵死「入口文件被改写使快照失效后，子资源通道依然可读」的逻辑漏洞）。
    abs_path, live_size = await _resolve_shared_file_path(
        db, row=row, verify_fingerprint=True, use_fingerprint_cache=True
    )
    meta = build_download_meta(row, live_size=live_size)
    if meta.get("preview_kind") != "html":
        raise FileShareSiteError("该分享不是 HTML，不提供同目录资源")

    # **先做统一路径规范化与磁盘收口**（含 `\` → `/` 归一、禁软链、白名单与保留项检查），
    # 再基于规范化的真实相对路径判入口与做冲突分享检查，杜绝 `sub\secret.html` 类反斜杠绕过。
    resolved = resolve_site_asset_path(abs_path, rel_path)
    real_root = os.path.realpath(os.path.dirname(abs_path))
    real_entry = os.path.realpath(abs_path)
    real_resolved = os.path.realpath(resolved)
    is_entry = real_resolved == real_entry
    meta["_is_entry"] = is_entry

    if not is_entry:
        canonical_rel = os.path.relpath(real_resolved, real_root).replace(os.sep, "/")
        entry_dir = posixpath.dirname(
            posixpath.normpath(str(row.rel_path or "").replace("\\", "/").strip("/"))
        )
        sibling_rel = posixpath.normpath(posixpath.join(entry_dir, canonical_rel))
        if await _has_conflicting_share(db, row=row, rel_path=sibling_rel):
            raise FileShareSiteError("该资源由另一条分享管理，不在此分享范围内")
        count = False

    if count:
        await _bump_view(db, row=row)
    # 第三个返回值是**入口文件所在目录的真实路径**：端点要用它做 fd 归属复核
    return resolved, meta, real_root


async def read_share_text(
    db: AsyncSession,
    *,
    share_id: str,
    token: Optional[str],
    viewer_user_id: Optional[str],
) -> Tuple[str, bool, Dict[str, Any]]:
    """读文本内容供页内渲染：返回 ``(text, truncated, meta)``。

    超限时只读前 ``MAX_PREVIEW_TEXT_BYTES`` 字节并标记 ``truncated``：几十 MB 的日志塞进
    DOM 只会让访客的浏览器卡死，不如老实说「只显示前 2 MB」。
    """
    import asyncio

    row = await _authorize(db, share_id=share_id, token=token, viewer_user_id=viewer_user_id)
    abs_path, live_size = await _resolve_shared_file_path(db, row=row)

    def _read() -> Tuple[str, bool]:
        with open(abs_path, "rb") as fh:
            raw = fh.read(MAX_PREVIEW_TEXT_BYTES + 1)
        truncated = len(raw) > MAX_PREVIEW_TEXT_BYTES
        if truncated:
            raw = raw[:MAX_PREVIEW_TEXT_BYTES]
        # 用 replace 而不是忽略错误：预览页把个别坏字节显示成 � 比整篇报错有用
        return raw.decode("utf-8", errors="replace"), truncated

    text, truncated = await asyncio.to_thread(_read)
    meta = build_download_meta(row, live_size=live_size)
    await _bump_view(db, row=row)
    return text, truncated, meta


async def resolve_download(
    db: AsyncSession,
    *,
    share_id: str,
    token: Optional[str],
    viewer_user_id: Optional[str],
    client_ip: str,
    count: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    """校验通过后返回 ``(绝对路径, 元信息)``；这是唯一会给下载计数 +1 的入口。

    ``count=False`` 供 HEAD 探测使用：落地页要用它判断「令牌还能不能用、文件还是不是那一版」，
    这类探测不该被算成一次下载，否则打开几次页面计数就虚高。

    ``assert_download_allowed`` 放在 ``_authorize`` **之后**、取文件之前。

    顺序理由要说准（第一版写错了，容易让后人对"隐私"产生错误信心）：**「这条分享关没关
    下载」不是秘密**——访客首屏的 meta 就免密下发 `viewer_ui.allow_download`，前端要靠它
    决定画不画下载按钮（见 spec §2.6）。所以这里放在 `_authorize` 之后，理由只是
    「未解锁的访客不该先拿到一个 403，再被要求输密码」这种交互一致性，以及
    「放 `_resolve_shared_file_path` 之前能少一次 stat 与哈希」的省事——
    **不是**在掩盖"关没关下载"这个事实。
    """
    row = await _authorize(db, share_id=share_id, token=token, viewer_user_id=viewer_user_id)
    assert_download_allowed(row)
    abs_path, live_size = await _resolve_shared_file_path(db, row=row)
    meta = build_download_meta(row, live_size=live_size)
    if not count:
        return abs_path, meta

    # 原子自增，避免并发下载丢计数（与会话分享同一写法）
    await db.execute(
        update(FileShare)
        .where(FileShare.id == row.id)
        .values(
            download_count=FileShare.download_count + 1,
            last_downloaded_at=datetime.now(),
        )
    )
    await db.commit()
    return abs_path, meta
