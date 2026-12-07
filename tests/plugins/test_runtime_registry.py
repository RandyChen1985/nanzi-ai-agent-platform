"""runtime 单活注册。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_ecology10_registers_and_is_active():
    from app.plugins.runtime.registry import (
        clear_registry_for_tests,
        get_active_plugin,
        get_active_plugin_key,
    )

    clear_registry_for_tests()
    # 触发自注册
    import app.plugins.ecology10.plugin as eco_plugin

    eco_plugin.ensure_registered()
    assert get_active_plugin_key() == "ecology10"
    plugin = get_active_plugin()
    assert plugin.key == "ecology10"
    assert plugin.AuthService is not None
    assert plugin.FlowService is not None
    assert plugin.FileService is not None
    assert plugin.UserService is not None
    assert plugin.DeptService is not None

