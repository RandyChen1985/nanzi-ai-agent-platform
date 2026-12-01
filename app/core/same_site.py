"""同源提交校验：缓解 SameSite=Lax 会话在 Lax+POST 窗口内的 CSRF 风险。

门户写操作要求 Origin/Referer 至少其一且与对外访问地址同源；MCP OAuth 确认
沿用较宽策略：仅当请求携带 Origin/Referer 时才校验（双缺仍放行）。
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import HTTPException, status
from starlette.requests import Request


def portal_expected_netloc() -> str:
    """当前门户对外地址的 netloc（运行期配置优先）。"""
    from app.core.config import settings
    from app.services.mcp.public_url import get_cached_public_url

    value = (get_cached_public_url() or str(settings.APP_PUBLIC_URL or "")).rstrip("/")
    base = value or "http://localhost:8001"
    return urlsplit(base).netloc


def same_site_submission(
    request: Request,
    expected_netloc: str,
    *,
    require_origin_or_referer: bool = False,
) -> bool:
    """校验 Origin/Referer 是否与 ``expected_netloc`` 同源。

    ``require_origin_or_referer=True`` 时，两者都缺直接拒绝（门户 Cookie 写操作）。
    """
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    if require_origin_or_referer and not origin and not referer:
        return False

    saw_header = False
    for value in (origin, referer):
        if not value:
            continue
        saw_header = True
        try:
            netloc = urlsplit(str(value)).netloc
        except ValueError:
            return False
        if not netloc or netloc != expected_netloc:
            return False

    if require_origin_or_referer:
        return saw_header
    return True


async def require_portal_same_site(request: Request) -> None:
    """FastAPI 依赖：门户 Cookie 认证的变更类接口须来自本站。"""
    expected = portal_expected_netloc()
    if not same_site_submission(request, expected, require_origin_or_referer=True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该操作必须来自本站页面",
        )