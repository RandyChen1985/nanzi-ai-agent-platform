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
    assert "开放权限" in view
    assert "调用日志" in view
    # Tab 顺序：配置 → 能力 → 调用日志 → 开放权限
    tab_block = view.split("v-for=\"tab in [", 1)[1].split("]\"", 1)[0]
    assert tab_block.index("'capabilities'") < tab_block.index("'calls'")
    assert tab_block.index("'calls'") < tab_block.index("'open_permissions'")
    assert "测试连接" in view
    assert "保存开放权限" in view
    assert "添加开放权限" in view
    assert "updatePluginOpenPermissions" in view
    assert "以下接口需在泛微开放平台对当前应用授权" in view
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
    assert "startAddCapability" in view
    # 三个动作同一工具栏一行：恢复默认 → 保存能力 → 添加能力
    assert 'data-cap-toolbar' in view
    toolbar = view.split('data-cap-toolbar', 1)[1].split("</div>", 1)[0]
    assert toolbar.index("恢复默认") < toolbar.index("保存能力") < toolbar.index("添加能力")
    # 添加/编辑走 Modal 弹窗，避免长列表下内联表单「点了没反应」
    assert "from '../components/Modal.vue'" in view or 'from "../components/Modal.vue"' in view
    assert 'capEditorOpen' in view
    assert 'data-cap-editor-modal' in view
    assert ":show=\"capEditorOpen\"" in view or ":show='capEditorOpen'" in view
    assert 'size="max-w-2xl"' in view
    assert "更新本条" in view
    assert "暂无能力，点击「添加能力」写入" in view
    # 能力/开放权限表：固定列宽保住「模块/名称/方法」，长路径折行；深色对比度
    assert 'data-cap-table' in view
    assert 'data-perm-table' in view
    cap_table = view.split('data-cap-table', 1)[1].split("</div>", 1)[0]
    assert "table-fixed" in cap_table
    assert "whitespace-nowrap" in cap_table
    assert "break-all" in cap_table
    assert "dark:text-slate-100" in cap_table
    assert "min-w-[52rem]" in cap_table
    api = (ROOT / "frontend/src/api/plugins.ts").read_text(encoding="utf-8")
    assert "/api/portal/plugins" in api
    assert "/probe" in api
    assert "/calls" in api
    assert "/capabilities" in api
    assert "/open-permissions" in api


def test_menu_seed_and_icon_include_plugin():
    seed = (ROOT / "app/services/menu_seed.py").read_text(encoding="utf-8")
    assert 'code="menu:plugin_management"' in seed
    assert 'code="element:plugin_management:view"' in seed
    assert 'code="element:plugin_management:edit"' in seed
    icons = (ROOT / "frontend/src/constants/menuIcons.ts").read_text(encoding="utf-8")
    assert "plugin:" in icons
