"""插件管理前端契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def test_plugin_management_route_and_perm():
    router = (ROOT / "frontend/src/router/index.ts").read_text(encoding="utf-8")
    assert 'path: \'plugins\'' in router or 'path: "plugins"' in router
    assert "menu:plugin_management" in router
    assert "PluginManagement" in router
    # 不做用户模式入口
    block = router.split("name: 'PluginManagement'")[1].split("name:")[0]
    assert "userModeAllowed" not in block


def test_plugin_management_view_has_tabs_and_api():
    view = (ROOT / "frontend/src/views/PluginManagement.vue").read_text(encoding="utf-8")
    assert "配置" in view
    assert "能力" in view
    assert "调用日志" in view
    assert "测试连接" in view
    # 配置项顺序：基址 → app_key → app_secret → corpid（密钥紧挨标识）
    pos_base = view.index("OpenAPI 基址")
    pos_key = view.index("应用标识 app_key")
    pos_secret = view.index("应用密钥 app_secret")
    pos_corp = view.index("公司 ID corpid")
    assert pos_base < pos_key < pos_secret < pos_corp
    assert "保存能力" in view
    assert "恢复默认" in view
    assert "添加能力" in view
    assert "removeCapability" in view
    assert "startEditCapability" in view
    api = (ROOT / "frontend/src/api/plugins.ts").read_text(encoding="utf-8")
    assert "/api/portal/plugins" in api
    assert "/probe" in api
    assert "/calls" in api
    assert "/capabilities" in api


def test_menu_seed_and_icon_include_plugin():
    seed = (ROOT / "app/services/menu_seed.py").read_text(encoding="utf-8")
    assert 'code="menu:plugin_management"' in seed
    assert 'code="element:plugin_management:view"' in seed
    assert 'code="element:plugin_management:edit"' in seed
    icons = (ROOT / "frontend/src/constants/menuIcons.ts").read_text(encoding="utf-8")
    assert "plugin:" in icons
