"""工作区 HTML 的目录级签名票据（画布多文件预览用）。

为什么票据签的是**目录前缀**而不是单个文件、为什么签名必须放在 URL 的**路径段**里，
见 `docs/superpowers/specs/2026-12-13-multifile-html-canvas-design.md` 的不变量 1、2：

- 签单文件时，同目录 `./css/style.css`、`./js/app.js` 的请求一个都过不了校验；
- 放 query 时，`new URL('css/a.css', '/serve/x/index.html?exp=..&sig=..')` 会把 query 丢掉，
  相对引用随即变成未授权请求；放进路径段则在相对解析后原样保留。

密钥与产物下载 token 同源（`ARTIFACT_TOKEN_SECRET`，未配置回退 `ENCRYPTION_KEY`），
但用 `fs-serve:v1:` 做域隔离，两种 token 不能互相顶用。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.utils.fs_paths import get_data_base_dir
from app.utils.static_asset_mime import STATIC_ASSET_MIME_TYPES
from app.utils.static_asset_mime import is_blocked_asset_path as _is_blocked_asset_path
from app.utils.static_asset_mime import serve_mime_type as _serve_mime_type

#: 票据有效期（秒）。窗口内可反复加载同一目录下的资源；过期后画布需重新换票。
SERVE_TICKET_TTL_SECONDS = 600

_TICKET_DOMAIN = "fs-serve:v1"


@dataclass(frozen=True)
class VerifiedServeTicket:
    """验签结果：被签目录 + **签发时**该目录的物理真实路径。"""

    prefix: str
    real_root: str

#: 扩展名 → Content-Type 的映射表在 `app/utils/static_asset_mime.py`（与文件分享共用）。
#: 这里保留同名导出，调用方不必关心它放在哪。
SERVE_MIME_TYPES = STATIC_ASSET_MIME_TYPES



def _secret() -> bytes:
    """签名密钥：优先专用配置，回退平台加密密钥（与产物下载 token 同一回退口径）。"""
    dedicated = str(getattr(settings, "ARTIFACT_TOKEN_SECRET", "") or "").strip()
    return (dedicated or settings.ENCRYPTION_KEY).encode("utf-8")


def _normalize_prefix(prefix: str) -> str:
    """把目录前缀规范成「无首尾斜杠、无 `..`」的相对路径；非法返回空串。"""
    parts = [part for part in str(prefix or "").replace("\\", "/").split("/") if part]
    if not parts or any(part in {".", ".."} for part in parts):
        return ""
    return "/".join(parts)


def serve_mime_type(filename: str) -> str:
    """按扩展名给静态资源 MIME；未命中回 `application/octet-stream`。"""
    return _serve_mime_type(filename)


def is_blocked_serve_path(rel_path: str) -> bool:
    """路径里出现平台保留项（`.trash` / `.versions` / 元数据文件）即拒绝。

    判定集中在 `app/utils/static_asset_mime.is_blocked_asset_path`：文件分享的
    `/site/` 也用它，避免两处各维护一份保留项清单。
    """
    return _is_blocked_asset_path(rel_path)


def ancestor_prefixes(rel_path: str) -> List[str]:
    """`a/b/c/x.css` → `['a/b/c', 'a/b', 'a']`（由深到浅）。

    票据签的是目录，serve 只拿到文件路径，因此把每一级祖先都当作候选前缀验一次：
    命中的那级就是被签目录，比越出它即失败。
    """
    parts = [part for part in str(rel_path or "").replace("\\", "/").split("/") if part]
    return ["/".join(parts[:index]) for index in range(len(parts) - 1, 0, -1)]


def _prefix_real_root(prefix: str) -> str:
    """被签目录在磁盘上的**物理**真实路径。

    为什么签名必须覆盖它（而不是只签相对路径字符串）：serve 端点免鉴权、没有身份可
    重判 ACL，前缀指向哪个物理目录完全由当前文件系统状态决定。只签字符串时，用户把
    自己的 `demo/` 换成 `demo -> ../../team/acme` 软链，serve 侧重新 realpath 就会把
    「被签目录」解析成团队空间，`data/` 内任意已知路径都能读（跨租户 / `.trash` /
    `.versions` 一起破）。把真实路径一起签进去后，目录一旦被换，重算的签名必然对不上。
    """
    data_root = os.path.realpath(get_data_base_dir())
    return os.path.realpath(os.path.join(data_root, prefix.replace("/", os.sep)))


def _signature(prefix: str, real_root: str, expires_at: int) -> str:
    message = f"{_TICKET_DOMAIN}:{prefix}:{real_root}:{int(expires_at)}".encode("utf-8")
    digest = hmac.new(_secret(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_serve_ticket(prefix: str, expires_at: int) -> str:
    """给「入口页所在目录」签票据。"""
    normalized = _normalize_prefix(prefix)
    if not normalized:
        raise ValueError("目录前缀不合法，无法签发预览票据")
    if is_blocked_serve_path(normalized):
        raise ValueError("平台保留目录不支持目录预览")
    return _signature(normalized, _prefix_real_root(normalized), int(expires_at))


def verify_serve_ticket(
    rel_path: str,
    expires_at: Any,
    signature: str,
    *,
    now: Optional[int] = None,
) -> Optional[VerifiedServeTicket]:
    """校验票据并返回**被签目录 + 其真实路径**；失败返回 `None`（调用方统一 403）。

    命中任意一级祖先前缀即通过：票据覆盖入口页所在子树（同目录 + 子目录），
    `../` 跨出子树的引用会因此失败——这是刻意收敛，不是缺陷。

    真实路径由本函数当场重算并参与 HMAC 比对：签发后目录被换软链/替换时签名对不上，
    调用方拿不到 `VerifiedServeTicket`，也就不会用攻击者指定的目录去做包含判定。
    """
    if not signature:
        return None
    try:
        expires = int(expires_at)
    except (TypeError, ValueError):
        return None
    current = int(now if now is not None else time.time())
    # `exp == now` 也算过期（否则票据能多活近 1 秒）；上界挡住任何「比签发策略更长」的票据
    if expires <= current or expires > current + SERVE_TICKET_TTL_SECONDS + 60:
        return None
    for prefix in ancestor_prefixes(rel_path):
        real_root = _prefix_real_root(prefix)
        if hmac.compare_digest(_signature(prefix, real_root, expires), signature):
            return VerifiedServeTicket(prefix=prefix, real_root=real_root)
    return None
