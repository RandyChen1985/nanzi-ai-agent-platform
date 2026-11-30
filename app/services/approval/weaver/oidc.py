"""流程中心 Portal OIDC Header（调用方注入；不读 Mozi/DB 会话）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

OIDC_KEY_AUTH = "OidcAuthorization"
OIDC_KEY_MODE = "OidcAuthorizationMode"
PORTAL_OIDC_MODE_DEFAULT = "public"


@dataclass(frozen=True)
class PortalOidcHeaders:
    """用户级 OIDC：``OidcAuthorization`` + ``OidcAuthorizationMode``。"""

    authorization: str
    authorization_mode: str = PORTAL_OIDC_MODE_DEFAULT

    def as_headers(self) -> dict[str, str]:
        return {
            OIDC_KEY_AUTH: self.authorization,
            OIDC_KEY_MODE: self.authorization_mode,
        }


class PortalOidcMissingError(RuntimeError):
    """缺少 Portal 调用所需的 OIDC 凭据。"""


def require_portal_oidc(connection: dict[str, Any] | None = None, *, oidc: PortalOidcHeaders | None = None) -> PortalOidcHeaders:
    """从显式 oidc 或 connection.portal_oidc 取 Header；二者皆无则报错。

    nanzi v1 不实现 Cookie / DB ``user_integration_params`` 加载（Mozi 路径）。
    """
    if oidc is not None:
        auth = (oidc.authorization or "").strip()
        if not auth:
            raise PortalOidcMissingError("PortalOidcHeaders.authorization 为空")
        return oidc
    if isinstance(connection, dict):
        block = connection.get("portal_oidc")
        if isinstance(block, dict):
            auth = str(block.get("authorization") or block.get("OidcAuthorization") or "").strip()
            mode = str(
                block.get("authorization_mode")
                or block.get("OidcAuthorizationMode")
                or PORTAL_OIDC_MODE_DEFAULT
            ).strip() or PORTAL_OIDC_MODE_DEFAULT
            if auth:
                return PortalOidcHeaders(authorization=auth, authorization_mode=mode)
    raise PortalOidcMissingError(
        "缺少流程中心 OIDC；请传入 PortalOidcHeaders，或 connection['portal_oidc']"
    )


def load_portal_oidc_from_session(*_args: object, **_kwargs: object) -> PortalOidcHeaders:
    """Mozi 会话 / Cookie OIDC 同步在 nanzi v1 未接入。"""
    raise NotImplementedError(
        "nanzi approval v1 不从会话/Cookie 加载 OIDC；请由调用方传入 PortalOidcHeaders"
    )
