"""应用中心前端契约：路由、用户模式入口、菜单种子与目录。

锁定 ADR：薄目录 + 场景 App；费用分析为 P0 只读样板壳（通道②接线前 status=示意）；
审批壳保留但不计入平台闭环；不含商店能力。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import menu_seed

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
ROUTER = ROOT / "frontend/src/router/index.ts"
USER_MODE = ROOT / "frontend/src/constants/userModeMenu.ts"
CATALOG = ROOT / "frontend/src/constants/appCenterCatalog.ts"
APP_CENTER = ROOT / "frontend/src/views/AppCenter.vue"
DRAWER = ROOT / "frontend/src/components/apps/AppCenterDetailDrawer.vue"
APPROVAL = ROOT / "frontend/src/views/apps/ApprovalApp.vue"
EXPENSE = ROOT / "frontend/src/views/apps/ExpenseAnalysisApp.vue"
STUB = ROOT / "frontend/src/views/apps/AppStub.vue"
SESSION_CLEANUP = ROOT / "frontend/src/utils/sessionCleanup.ts"
MYSQL_SEED = ROOT / "db-prod" / "V229-add-app-center-menu.sql"
PG_SEED = ROOT / "db-prod-pg" / "V129-add-app-center-menu.sql"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def _node(code: str):
    for node in menu_seed.BUILTIN_MENU_SEED:
        if node.code == code:
            return node
    raise AssertionError(f"seed 缺少节点 {code}")


def test_menu_app_center_page_node():
    node = _node("menu:app_center")
    assert node.node_type == menu_seed.NODE_PAGE
    assert node.label == "应用中心"
    assert node.parent_code == "group:assistant"
    assert node.path == "/dashboard/app-center"
    assert node.permission_code is None
    assert node.icon == "widget"
    assert "AppCenter" in (node.active_route_names or "")
    assert "AppApproval" in (node.active_route_names or "")
    assert "AppExpenseAnalysis" in (node.active_route_names or "")


def test_page_path_whitelisted():
    assert "/dashboard/app-center" in menu_seed.ALLOWED_PAGE_PATHS


def test_seed_migrations_contain_app_center_node():
    for path in (MYSQL_SEED, PG_SEED):
        sql = _read(path)
        assert "menu:app_center" in sql
        assert "/dashboard/app-center" in sql
        assert "NOT EXISTS" in sql.upper()
        assert "前端路由" in sql or "fallback" in sql.lower() or "用户模式" in sql


def test_router_registers_app_center_without_perm():
    src = _read(ROUTER)
    for path, name in (
        ("app-center", "AppCenter"),
        ("apps/approval", "AppApproval"),
        ("apps/expense", "AppExpenseAnalysis"),
        ("apps/:slug", "AppStub"),
    ):
        assert f"path: '{path}'" in src
        assert f"name: '{name}'" in src
        segment = src.split(f"path: '{path}'", 1)[1].split("},", 1)[0]
        assert "meta.perm" not in segment
        assert "perm:" not in segment
    # 费用专用路由须在 :slug 之前，避免被通配吞掉
    expense_pos = src.index("path: 'apps/expense'")
    slug_pos = src.index("path: 'apps/:slug'")
    assert expense_pos < slug_pos


def test_user_mode_menu_exposes_app_center():
    menu = _read(USER_MODE)
    assert 'key: "app-center"' in menu
    assert 'label: "应用中心"' in menu
    assert 'path: "/dashboard/app-center"' in menu
    assert '"/dashboard/apps"' in menu


def test_catalog_seeds_primary_sample_apps():
    catalog = _read(CATALOG)
    for needle in ("审批中心", "费用分析", "/dashboard/apps/approval", "/dashboard/apps/expense", "示意"):
        assert needle in catalog
    for category in ("审批协作", "数据分析", "消息通知", "运维工具"):
        assert category in catalog
    for status in ("可用", "示意", "占位"):
        assert f'"{status}"' in catalog or f"'{status}'" in catalog
    assert "capabilities" in catalog
    assert "keywords" in catalog
    assert "APP_CENTER_PINNED_STORAGE_PREFIX" in catalog
    assert "pinnedStorageKeyForUser" in catalog
    assert "matchesAppCenterQuery" in catalog
    # 费用只读样板：通道②路径已接线，目录可标「可用」（仍依赖环境绑定 Agent）
    expense_block = catalog.split('id: "expense"', 1)[1].split("},", 1)[0]
    assert 'status: "可用"' in expense_block
    assert "APP_CENTER_EXPENSE_AGENT_ID" in expense_block or "APP_CENTER_EXPENSE_AGENT_ID" in catalog


def test_pinned_storage_is_user_scoped_and_cleaned_on_logout():
    catalog = _read(CATALOG)
    cleanup = _read(SESSION_CLEANUP)
    assert "APP_CENTER_PINNED_STORAGE_PREFIX" in catalog
    assert 'app-center-pinned-ids:' in catalog
    assert "app-center-pinned-ids:" in cleanup
    assert "app-center-pinned-ids" in cleanup


def test_app_center_page_has_feishu_style_ia():
    src = _read(APP_CENTER)
    assert "应用中心" in src
    assert "场景应用 · 基于平台能力的可替换入口" in src
    assert "搜索应用" in src or 'placeholder="搜索' in src
    assert "APP_CENTER_CATALOG" in src
    assert "APP_CENTER_CATEGORY_CHIPS" in src
    assert "常用" in src
    assert "AppCenterDetailDrawer" in src
    assert "matchesAppCenterQuery" in src
    assert "钉到常用" in src or "togglePin" in src
    for banned in ("付费", "评分", "评论", "安装审核", "演示视频"):
        assert banned not in src


def test_detail_drawer_primary_cta_and_pin():
    src = _read(DRAWER)
    assert "打开应用" in src
    assert "钉到常用" in src
    assert "permissionsHint" in src or "权限提示" in src
    assert "fullDescription" in src or "应用说明" in src
    assert "publisher" in src or "平台内置" in src
    for banned in ("付费", "评分", "评论", "卸载", "安装到"):
        assert banned not in src


def test_approval_stub_mentions_mozi_and_fake_todos():
    src = _read(APPROVAL)
    assert "审批中心（原型）" in src
    assert "Mozi/平台 Agent API" in src
    assert "待我处理" in src
    assert "差旅报销" in src
    assert "返回应用中心" in src


def test_expense_readonly_sample_shell_exists():
    src = _read(EXPENSE)
    assert "费用分析" in src
    assert "APP_ID" in src
    assert 'expense' in src
    assert "通道②" in src
    assert "分析费用" in src
    assert "execution_id" in src
    assert "返回应用中心" in src
    assert "只读" in src
    assert "/api/portal/app-center/apps/" in src
    assert "/invoke" in src
    assert "APP_CENTER_EXPENSE_AGENT_ID" in src


def test_portal_registers_app_center_api():
    api = _read(ROOT / "app/api/portal/api.py")
    assert "app_center" in api
    assert 'prefix="/app-center"' in api
    endpoint = _read(ROOT / "app/api/portal/endpoints/app_center.py")
    assert '/apps/{app_id}/gate' in endpoint
    assert '/apps/{app_id}/invoke' in endpoint
    assert "assert_app_callable" in endpoint
    assert "invoke_app_channel2" in endpoint


def test_generic_stub_shell_exists():
    src = _read(STUB)
    assert "返回应用中心" in src
    assert "场景应用壳占位" in src
