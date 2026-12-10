"""插件配置与调用报文处理（无基础设施）。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_redact_access_token_request_hides_app_secret():
    from app.services.plugin_call_log_service import redact_auth_payload

    out = redact_auth_payload(
        "auth.access_token", {"app_key": "k", "app_secret": "super-secret"}
    )
    assert "super-secret" not in out
    assert "***" in out
    assert "k" in out


def test_redact_flow_body_hides_access_token():
    from app.services.plugin_call_log_service import redact_auth_payload

    out = redact_auth_payload(
        "flow.submit", {"access_token": "tok-live", "requestId": "1"}
    )
    assert "tok-live" not in out
    assert "***" in out
    assert "1" in out


def test_truncate_body_at_256kib():
    from app.services.plugin_call_log_service import truncate_body

    raw = "x" * (256 * 1024 + 10)
    out = truncate_body(raw)
    assert out is not None
    assert out.endswith("…[truncated]")
    assert len(out.encode("utf-8")) <= 256 * 1024 + 20


def test_derive_status_rules():
    from app.models.plugin_settings import AIPluginSetting
    from app.services.plugin_settings_service import derive_status

    assert derive_status(None) == "未配置"
    row = AIPluginSetting(plugin_key="ecology10", enabled=False)
    assert derive_status(row) == "未配置"
    row.base_url = "https://oa/papi/openapi"
    row.app_key = "ak"
    row.corpid = "c1"
    row.app_secret_encrypted = "cipher"
    assert derive_status(row) == "已停用"
    row.enabled = True
    assert derive_status(row) == "已启用"


def test_normalize_and_resolve_capabilities():
    from app.models.plugin_settings import AIPluginSetting
    from app.plugins.ecology10.plugin import ensure_registered
    from app.plugins.runtime.registry import clear_registry_for_tests
    from app.services.plugin_settings_service import (
        normalize_capabilities,
        resolve_capabilities,
    )

    clear_registry_for_tests()
    ensure_registered()
    defaults, customized = resolve_capabilities("ecology10", None)
    assert customized is False
    assert any(c["path"] == "/oauth2/access_token" for c in defaults)

    row = AIPluginSetting(plugin_key="ecology10")
    row.capabilities_json = [
        {
            "module": "认证",
            "name": "自定义",
            "method": "get",
            "path": "/oauth2/authorize",
        }
    ]
    caps, customized = resolve_capabilities("ecology10", row)
    assert customized is True
    assert caps == [
        {
            "module": "认证",
            "name": "自定义",
            "method": "GET",
            "path": "/oauth2/authorize",
        }
    ]
    assert normalize_capabilities([]) == []


def test_normalize_capabilities_rejects_bad_method():
    import pytest
    from app.services.plugin_settings_service import normalize_capabilities

    with pytest.raises(ValueError, match="方法不支持"):
        normalize_capabilities(
            [{"module": "a", "name": "b", "method": "TRACE", "path": "/x"}]
        )


def test_normalize_and_resolve_open_permissions_independent_of_capabilities():
    from app.models.plugin_settings import AIPluginSetting
    from app.plugins.ecology10.plugin import ensure_registered
    from app.plugins.runtime.registry import clear_registry_for_tests
    from app.services.plugin_settings_service import (
        resolve_capabilities,
        resolve_open_permissions,
    )

    clear_registry_for_tests()
    ensure_registered()
    defaults, customized = resolve_open_permissions("ecology10", None)
    assert customized is False
    assert any(c["path"] == "/papi/openapi/oauth2/access_token" for c in defaults)
    assert any(
        c["path"]
        == "/papi/openapi/api/workflow/pathdef/openapi/getBaseInfoByCondition"
        for c in defaults
    )

    row = AIPluginSetting(plugin_key="ecology10")
    row.capabilities_json = [
        {
            "module": "认证",
            "name": "仅能力定制",
            "method": "GET",
            "path": "/oauth2/authorize",
        }
    ]
    caps, caps_custom = resolve_capabilities("ecology10", row)
    perms, perms_custom = resolve_open_permissions("ecology10", row)
    assert caps_custom is True
    assert caps[0]["name"] == "仅能力定制"
    assert perms_custom is False
    assert len(perms) == len(defaults)

    row.open_permissions_json = [
        {
            "module": "认证",
            "name": "仅权限定制",
            "method": "post",
            "path": "/oauth2/access_token",
        }
    ]
    perms2, perms_custom2 = resolve_open_permissions("ecology10", row)
    assert perms_custom2 is True
    assert perms2 == [
        {
            "module": "认证",
            "name": "仅权限定制",
            "method": "POST",
            "path": "/oauth2/access_token",
        }
    ]
    caps2, _ = resolve_capabilities("ecology10", row)
    assert caps2[0]["name"] == "仅能力定制"
