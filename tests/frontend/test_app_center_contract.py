"""应用中心前端契约：路由、用户模式入口、菜单种子与原型目录。

锁定：薄目录 + 日抛型占位应用壳；不接真实 Agent / 事件通道。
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
APPROVAL = ROOT / "frontend/src/views/apps/ApprovalApp.vue"
STUB = ROOT / "frontend/src/views/apps/AppStub.vue"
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
        ("apps/:slug", "AppStub"),
    ):
        assert f"path: '{path}'" in src
        assert f"name: '{name}'" in src
        segment = src.split(f"path: '{path}'", 1)[1].split("},", 1)[0]
        assert "meta.perm" not in segment
        assert "perm:" not in segment


def test_user_mode_menu_exposes_app_center():
    menu = _read(USER_MODE)
    assert 'key: "app-center"' in menu
    assert 'label: "应用中心"' in menu
    assert 'path: "/dashboard/app-center"' in menu
    assert '"/dashboard/apps"' in menu


def test_catalog_seeds_primary_sample_apps():
    catalog = _read(CATALOG)
    for needle in ("审批中心", "费用分析", "/dashboard/apps/approval", "示意"):
        assert needle in catalog


def test_app_center_page_copy_and_search():
    src = _read(APP_CENTER)
    assert "应用中心" in src
    assert "场景应用 · 基于平台能力的日抛型入口" in src
    assert "搜索应用" in src or "placeholder=\"搜索应用" in src
    assert "APP_CENTER_CATALOG" in src


def test_approval_stub_mentions_mozi_and_fake_todos():
    src = _read(APPROVAL)
    assert "审批中心（原型）" in src
    assert "Mozi/平台 Agent API" in src
    assert "待我处理" in src
    assert "差旅报销" in src


def test_generic_stub_shell_exists():
    src = _read(STUB)
    assert "返回应用中心" in src
    assert "日抛型应用壳占位" in src
