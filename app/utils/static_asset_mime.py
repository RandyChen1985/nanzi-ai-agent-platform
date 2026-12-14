"""静态资源 MIME 与编码探测：画布「目录预览」与文件分享「同目录资源」共用。

为什么单独抽出来：
- 两边都要「按扩展名给浏览器**能用**的 MIME」——错了会被 `nosniff` 直接拒绝执行；
- 两边都要「按真实编码声明 charset」——工作区里存在 GBK 存盘的 HTML/CSS，
  硬写 `utf-8` 会让中文变乱码，而 `/preview` 那条「给人看的文本」链路已经有一套探测口径，
  再复制一份必然漂移。

``serve_mime_type` 的映射表刻意是**白名单**：未命中一律
``application/octet-stream``，调用方据此决定「不服务」或「以附件下发」。
"""

from __future__ import annotations

import os
from typing import Dict

from app.utils.text_encoding import UTF8, detect_text_encoding

#: 文本类资源的编码探测窗口。与 `/preview` 同一口径（只看开头，够判 UTF-8 / GBK / UTF-16）。
TEXT_ASSET_PROBE_BYTES = 64 * 1024

#: ``TextEncoding.name`` → IANA charset。
TEXT_ASSET_CHARSETS: Dict[str, str] = {
    "utf-8": "utf-8",
    "utf-8-sig": "utf-8",
    "gb18030": "gb18030",
    "utf-16-le": "utf-16le",
    "utf-16-be": "utf-16be",
}

#: 扩展名 → Content-Type（唯一来源，**只给类型不带 charset**）。
#:
#: 与 `/preview` 的 `text/plain` 策略故意不同：那边是给「人看的文本」，这里要给浏览器
#: 当脚本 / 样式 / 字体用。charset 由 `text_asset_charset()` 按真实编码补。
STATIC_ASSET_MIME_TYPES: Dict[str, str] = {
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".cjs": "text/javascript",
    ".json": "application/json",
    ".map": "application/json",
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".wasm": "application/wasm",
    ".txt": "text/plain",
    ".xml": "text/xml",
    ".csv": "text/csv",
}

#: 需要按真实编码声明 charset 的类型前缀。
TEXTUAL_MEDIA_PREFIXES = (
    "text/",
    "application/json",
    "application/xml",
    "application/manifest",
)

#: 静态资源里永远不允许出现的路径段（回收站 / 历史版本 / 平台内部元数据）。
#:
#: 画布目录预览与文件分享共用同一份：两份各写一个常量，迟早在某一边漏掉新的保留项。
BLOCKED_ASSET_SEGMENTS = frozenset(
    {
        ".trash",
        ".trash_meta.json",
        ".versions",
        ".versions_archive",
        ".deleted",
    }
)


def is_blocked_asset_path(rel_path: str) -> bool:
    """路径里出现**点段**或平台保留项即拒绝（大小写不敏感，逐段匹配）。

    为什么连任意点段一起拒：`.env` / `.env.local` / `.git/config` / `.npmrc` 这类文件在
    工作区里很常见，却从来不是网页资源。只按扩展名白名单拦得住 `/site/`，拦不住
    `/chat/fs/serve/`（那条对目录内**任意**非点文件都放行，见 spec §5.2 的口径说明）——
    能力 URL 会进截图与访问日志，把点文件一起关掉才是两条链路的共同底线。
    """
    parts = [part for part in str(rel_path or "").replace("\\", "/").split("/") if part]
    if any(part.startswith(".") for part in parts):
        return True
    return any(part.lower() in BLOCKED_ASSET_SEGMENTS for part in parts)


#: 会被浏览器当**文档**渲染、因而必须带 `CSP: sandbox` 的类型。
#:
#: HTML 之外还有 SVG / XML —— 它们同样能执行脚本；少了这一层，一个
#: `<svg><script>…</script></svg>` 只要被直接打开，脚本就以**站点同源身份**运行。
SANDBOXED_DOCUMENT_TYPES = (
    "text/html",
    "image/svg+xml",
    "text/xml",
    "application/xml",
    "application/xhtml+xml",
)


#: 画布预览识别 MIME 但面向匿名访客 `/site/` 刻意不放行的数据/日志类扩展名。
#:
#: `.csv` / `.txt` / `.xml` 是工作区里高频出现的业务导出与日志文件，并非前端站点必须的
#: 静态资源；从 `/site/` 白名单收窄掉，降低子目录内业务数据被顺带公开的面。
SHARE_SITE_EXCLUDED_EXTENSIONS = frozenset({".csv", ".txt", ".xml"})


def serve_mime_type(filename: str) -> str:
    """按扩展名给静态资源 MIME；未命中回 `application/octet-stream`（= 不在白名单）。"""
    suffix = os.path.splitext(str(filename or ""))[1].lower()
    return STATIC_ASSET_MIME_TYPES.get(suffix, "application/octet-stream")


def is_static_asset_name(filename: str) -> bool:
    """是否是可以按「分享站点资源」下发的文件。

    额外排掉点文件与非前端数据/日志类扩展名（`.csv` / `.txt` / `.xml`）：
    `.secret.css` 这种「点文件 + 资源扩展名」会在名字层被挡下。
    """
    basename = os.path.basename(str(filename or ""))
    if not basename or basename.startswith("."):
        return False
    suffix = os.path.splitext(basename)[1].lower()
    if suffix in SHARE_SITE_EXCLUDED_EXTENSIONS:
        return False
    return serve_mime_type(basename) != "application/octet-stream"


def text_asset_charset(path: str) -> str:
    """按文件**真实**编码返回 IANA charset；探测无结论时返回空串（调用方不声明）。

    复用 `/preview` 的判断口径：前缀全是 ASCII 时 UTF-8 与 GBK 的字节完全一样，
    此时声明 charset 等于赌一把——猜错比不声明更糟。
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(TEXT_ASSET_PROBE_BYTES + 1)
    except OSError:
        return ""
    return charset_from_probe(head)


def charset_from_probe(head: bytes) -> str:
    """按文件头字节判 charset；无结论返回空串（纯 ASCII 前缀不猜）。"""
    truncated = len(head) > TEXT_ASSET_PROBE_BYTES
    probe = head[:TEXT_ASSET_PROBE_BYTES]
    encoding = detect_text_encoding(probe, truncated=truncated)
    if encoding is UTF8 and not any(byte >= 0x80 for byte in probe):
        return ""
    return TEXT_ASSET_CHARSETS.get(encoding.name, "utf-8")


def with_charset_fd(media_type: str, fd: int) -> str:
    """同上，但只读**已核对过的 fd**（不再按路径 open，避免把竞态窗口还回来）。"""
    if ";" in media_type or not media_type.startswith(TEXTUAL_MEDIA_PREFIXES):
        return media_type
    try:
        head = os.pread(fd, TEXT_ASSET_PROBE_BYTES + 1, 0)
    except OSError:
        return media_type
    charset = charset_from_probe(head)
    return f"{media_type}; charset={charset}" if charset else media_type


def with_charset(media_type: str, path: str) -> str:
    """给文本类 MIME 补 `; charset=<探测结果>`；非文本、已带参数或探测无结论时原样返回。"""
    if ";" in media_type or not media_type.startswith(TEXTUAL_MEDIA_PREFIXES):
        return media_type
    charset = text_asset_charset(path)
    return f"{media_type}; charset={charset}" if charset else media_type
