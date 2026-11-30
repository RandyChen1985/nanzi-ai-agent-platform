"""Weaver / 流程中心 Portal 配置（nanzi v1：纯环境变量，不读 DB external_sources）。

与 Mozi ``KSYUN_OA_*`` 语义对齐。Endpoint 在 Mozi 中常来自
``external_sources.connection.endpoints``；本包 v1 改为显式 env：

认证 / 应用：

- ``KSYUN_OA_AUTH_TOKEN`` — ESB 应用短 Token（``Authorization``）
- ``KSYUN_OA_COMPANY_CODE`` — 公司编码（日志 / 预留，默认空）
- ``KSYUN_OA_PCC_APP_ID`` / ``KSYUN_OA_PCC_APP_SECRET`` — 详情 AppId 签名
- ``KSYUN_OA_SSO_APP_ID`` / ``KSYUN_OA_SSO_APP_SECRET`` — SSO getToken（打开原单用）

Endpoint URL（完整 URL，含 path）：

- ``KSYUN_OA_TODO_URL``（兼容别名 ``KSYUN_OA_TODO_LIST_URL``）— TodoList
- ``KSYUN_OA_APPROVE_URL`` — Submit
- ``KSYUN_OA_REJECT_URL`` — Reject
- ``KSYUN_OA_DETAIL_URL`` — Details

可选：``KSYUN_OA_PORTAL_BASE_URL``（如
``https://oa.example/api/ksyun/workflow/portal``）在未单独配置上述 URL 时
派生 ``…/pulsarWorkflowTodoList`` 等路径。

可选：``KSYUN_OA_HTTP_TIMEOUT``（秒，默认 30）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any, Mapping

from app.services.approval.weaver.constants import (
    API_KEY_APPROVE,
    API_KEY_DETAIL,
    API_KEY_REJECT,
    API_KEY_TODO_LIST,
)
from app.services.approval.weaver.errors import WeaverConfigError

_DEFAULT_TIMEOUT = 30.0

_PORTAL_PATHS = {
    API_KEY_TODO_LIST: "pulsarWorkflowTodoList",
    API_KEY_APPROVE: "pulsarWorkflowSubmit",
    API_KEY_REJECT: "pulsarWorkflowReject",
    API_KEY_DETAIL: "pulsarWorkflowDetails",
}


@dataclass(frozen=True)
class WeaverPortalConfig:
    """运行时 Portal 配置快照。"""

    auth_token: str = ""
    company_code: str = ""
    pcc_app_id: str = ""
    pcc_app_secret: str = ""
    sso_app_id: str = ""
    sso_app_secret: str = ""
    todo_url: str = ""
    approve_url: str = ""
    reject_url: str = ""
    detail_url: str = ""
    timeout: float = _DEFAULT_TIMEOUT

    @classmethod
    def from_settings(
        cls,
        overrides: Mapping[str, Any] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> WeaverPortalConfig:
        """从环境变量装载；``overrides`` 可覆盖同名字段（测试用）。"""
        cfg = load_config(environ=environ)
        if not overrides:
            return cfg
        allowed = {f.name for f in cfg.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        patch = {k: v for k, v in overrides.items() if k in allowed}
        return replace(cfg, **patch) if patch else cfg

    def require_auth_token(self) -> str:
        return self.require_esb_token()

    def require_esb_token(self) -> str:
        tok = (self.auth_token or "").strip()
        if not tok:
            raise WeaverConfigError(
                "流程中心 ESB auth_token 未配置；请设置环境变量 KSYUN_OA_AUTH_TOKEN"
            )
        return tok

    def require_pcc_credentials(self) -> tuple[str, str]:
        app_id = (self.pcc_app_id or "").strip()
        app_secret = (self.pcc_app_secret or "").strip()
        if not app_id or not app_secret:
            raise WeaverConfigError(
                "流程中心详情缺少 AppId/AppSecret；请配置 "
                "KSYUN_OA_PCC_APP_ID / KSYUN_OA_PCC_APP_SECRET"
            )
        return app_id, app_secret

    def url_for(self, api_key: str) -> str:
        """按 Mozi api_key 取 endpoint URL。"""
        mapping = {
            API_KEY_TODO_LIST: self.todo_url,
            API_KEY_APPROVE: self.approve_url,
            API_KEY_REJECT: self.reject_url,
            API_KEY_DETAIL: self.detail_url,
        }
        if api_key not in mapping:
            raise WeaverConfigError(f"未知 Portal api_key={api_key}")
        url = (mapping[api_key] or "").strip().rstrip("/")
        if not url:
            env_hint = {
                API_KEY_TODO_LIST: "KSYUN_OA_TODO_URL",
                API_KEY_APPROVE: "KSYUN_OA_APPROVE_URL",
                API_KEY_REJECT: "KSYUN_OA_REJECT_URL",
                API_KEY_DETAIL: "KSYUN_OA_DETAIL_URL",
            }[api_key]
            raise WeaverConfigError(
                f"Portal URL 未配置（api_key={api_key}）；请设置 {env_hint} "
                "或 KSYUN_OA_PORTAL_BASE_URL"
            )
        return url

    def require_todo_url(self) -> str:
        return self.url_for(API_KEY_TODO_LIST)

    def require_approve_url(self) -> str:
        return self.url_for(API_KEY_APPROVE)

    def require_reject_url(self) -> str:
        return self.url_for(API_KEY_REJECT)

    def require_detail_url(self) -> str:
        return self.url_for(API_KEY_DETAIL)


def _derive_from_base(base: str, leaf: str) -> str:
    root = base.rstrip("/")
    if not root:
        return ""
    return f"{root}/{leaf}"


def _settings_get(key: str) -> str:
    """优先 settings（.env），再 os.environ；settings 不可用时静默回退。"""
    try:
        from app.core.config import settings

        value = getattr(settings, key, None)
        if value is not None and str(value).strip():
            return str(value).strip()
    except Exception:  # noqa: BLE001
        pass
    return str(os.environ.get(key, "") or "").strip()


def load_config(*, environ: Mapping[str, str] | None = None) -> WeaverPortalConfig:
    """从环境变量 / settings 装载配置；缺省字段允许为空，真正请求时再校验必需项。"""

    def get(key: str, default: str = "") -> str:
        if environ is not None:
            return str(environ.get(key, default) or "").strip()
        return _settings_get(key) or default

    base = get("KSYUN_OA_PORTAL_BASE_URL")
    todo = (
        get("KSYUN_OA_TODO_URL")
        or get("KSYUN_OA_TODO_LIST_URL")
        or _derive_from_base(base, _PORTAL_PATHS[API_KEY_TODO_LIST])
    )
    approve = get("KSYUN_OA_APPROVE_URL") or _derive_from_base(base, _PORTAL_PATHS[API_KEY_APPROVE])
    reject = get("KSYUN_OA_REJECT_URL") or _derive_from_base(base, _PORTAL_PATHS[API_KEY_REJECT])
    detail = get("KSYUN_OA_DETAIL_URL") or _derive_from_base(base, _PORTAL_PATHS[API_KEY_DETAIL])

    timeout_raw = get("KSYUN_OA_HTTP_TIMEOUT") or get("KSYUN_OA_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else _DEFAULT_TIMEOUT
    except ValueError:
        timeout = _DEFAULT_TIMEOUT

    return WeaverPortalConfig(
        auth_token=get("KSYUN_OA_AUTH_TOKEN"),
        company_code=get("KSYUN_OA_COMPANY_CODE"),
        pcc_app_id=get("KSYUN_OA_PCC_APP_ID"),
        pcc_app_secret=get("KSYUN_OA_PCC_APP_SECRET"),
        sso_app_id=get("KSYUN_OA_SSO_APP_ID"),
        sso_app_secret=get("KSYUN_OA_SSO_APP_SECRET"),
        todo_url=todo,
        approve_url=approve,
        reject_url=reject,
        detail_url=detail,
        timeout=timeout,
    )


def load_external_source_config(*_args: object, **_kwargs: object) -> WeaverPortalConfig:
    """Mozi DB ``external_sources`` 路径在 nanzi v1 未接入。"""
    raise NotImplementedError(
        "nanzi approval v1 仅支持环境变量配置（load_config / from_settings）；"
        "DB external_sources 路径尚未移植"
    )
