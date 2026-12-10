"""插件管理 Portal 端点契约（读源码，无基础设施）。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]


def test_plugins_endpoint_permissions_and_routes():
    src = (ROOT / "app/api/portal/endpoints/plugins.py").read_text(encoding="utf-8")
    assert 'element:plugin_management:view' in src
    assert 'element:plugin_management:edit' in src
    assert '"{plugin_key}/probe"' in src or "/{plugin_key}/probe" in src
    assert '"{plugin_key}/calls"' in src or "/{plugin_key}/calls" in src
    assert "/{plugin_key}/capabilities" in src
    assert "/{plugin_key}/open-permissions" in src
    assert "skip_call_log" not in src  # probe 在 service 层 skip
    api = (ROOT / "app/api/portal/api.py").read_text(encoding="utf-8")
    assert "plugins.router" in api
    assert 'prefix="/plugins"' in api


def test_probe_uses_skip_call_log():
    src = (ROOT / "app/services/plugin_settings_service.py").read_text(encoding="utf-8")
    assert "skip_call_log" in src
    assert "probe_plugin" in src
