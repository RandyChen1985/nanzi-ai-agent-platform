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
MYSQL_ADMIN_SEED = ROOT / "db-prod" / "V231-add-app-center-admin-menu.sql"
PG_ADMIN_SEED = ROOT / "db-prod-pg" / "V131-add-app-center-admin-menu.sql"
MYSQL_TOP_LEVEL = ROOT / "db-prod" / "V232-app-center-top-level-group.sql"
PG_TOP_LEVEL = ROOT / "db-prod-pg" / "V132-app-center-top-level-group.sql"
ADMIN_VIEW = ROOT / "frontend/src/views/AppCenterAdmin.vue"
ADMIN_DETAIL = ROOT / "frontend/src/views/AppCenterAdminDetail.vue"
ADMIN_API = ROOT / "frontend/src/api/appCenter.ts"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def _node(code: str):
    for node in menu_seed.BUILTIN_MENU_SEED:
        if node.code == code:
            return node
    raise AssertionError(f"seed 缺少节点 {code}")


def test_menu_app_center_page_node():
    group = _node("group:app_center")
    assert group.node_type == menu_seed.NODE_GROUP
    assert group.label == "应用中心"
    assert group.parent_code is None

    node = _node("menu:app_center")
    assert node.node_type == menu_seed.NODE_PAGE
    assert node.label == "应用中心"
    assert node.parent_code == "group:app_center"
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
    for needle in ("智能审批中心", "费用分析", "/dashboard/apps/approval", "/dashboard/apps/expense", "示意"):
        assert needle in catalog
    for category in ("审批协作", "数据分析", "消息通知", "运维工具"):
        assert category in catalog
    for status in ("可用", "示意", "占位", "停用", "草稿"):
        assert f'"{status}"' in catalog or f"'{status}'" in catalog
    assert "resolveStatusBadge" in catalog
    assert "status_badge" in catalog or "AppCenterServerStatusInput" in catalog
    assert "capabilities" in catalog
    assert "keywords" in catalog
    assert "APP_CENTER_PINNED_STORAGE_PREFIX" in catalog
    assert "pinnedStorageKeyForUser" in catalog
    assert "matchesAppCenterQuery" in catalog
    # 静态种子保守为「占位」；线上 status 由服务端 status_badge 覆盖
    expense_block = catalog.split('id: "expense"', 1)[1].split("},", 1)[0]
    assert 'status: "占位"' in expense_block
    for app_id in ("approval", "inbox-digest", "ops-checklist"):
        block = catalog.split(f'id: "{app_id}"', 1)[1].split("},", 1)[0]
        assert 'status: "占位"' in block
    assert "APP_CENTER_EXPENSE_AGENT_ID" in expense_block or "APP_CENTER_EXPENSE_AGENT_ID" in catalog


def test_pinned_storage_is_user_scoped_and_cleaned_on_logout():
    catalog = _read(CATALOG)
    cleanup = _read(SESSION_CLEANUP)
    assert "APP_CENTER_PINNED_STORAGE_PREFIX" in catalog
    assert 'app-center-pinned-ids:' in catalog
    assert "app-center-pinned-ids:" in cleanup
    assert "app-center-pinned-ids" in cleanup


def test_app_center_has_category_chips():
    """发现面：左侧分类 + 我的收藏 + 主题 chips。"""
    src = _read(APP_CENTER)
    assert "categoryFilter" in src
    assert "navItems" in src
    assert "__pinned__" in src
    assert "我的收藏" in src
    assert "企业应用统一入口" in src
    assert "查看全部" in src
    assert "loadCatalog" in src
    assert "themeTags" in src


def test_app_center_page_has_feishu_style_ia():
    src = _read(APP_CENTER)
    assert "应用中心" in src
    assert "精选应用" in src
    assert "今日推荐" in src
    # 发现面：侧栏分类 + Hero + 卡片网格 + 三榜近似
    assert "navItems" in src
    assert "filteredApps" in src
    assert "heroApp" in src
    assert "rankBoards" in src
    assert "launchApp" in src or "router.push" in src
    assert "此应用暂停服务" in src
    for banned in ("付费", "评分", "评论", "安装审核", "演示视频"):
        assert banned not in src
    assert "shouldShowAppTileStatusBadge" in src
    assert "APP_CENTER_STATUS_CLASS" in src
    assert "AppCenterFlowGuideBanner" in src
    assert "已显示本地目录" not in src
    assert "管理中心" in src
    # 工作台密度：不做商店大 Banner 渐变；推荐优先 platform-lab
    assert "from-blue-600 via-sky-600 to-cyan-500" not in src
    assert 'a.id === "platform-lab"' in src


def test_app_center_external_launch_contract():
    page = _read(APP_CENTER)
    api = _read(ROOT / "frontend/src/api/appCenter.ts")
    assert "createExternalTicket" in api
    assert "/external-ticket" in api
    assert "isExternalLaunch" in page
    assert "window.open" in page


def test_app_center_pin_without_drawer():
    """收藏在卡片上完成（@click.stop），不依赖先开抽屉。"""
    src = _read(APP_CENTER)
    assert "togglePin" in src
    assert "savePinnedAppIds" in src
    assert "@click.stop" in src
    assert DRAWER.exists()


def test_detail_drawer_primary_cta_and_pin():
    test_app_center_pin_without_drawer()
    drawer = _read(DRAWER)
    assert "打开应用" in drawer or "打开" in drawer
    assert "toggle-pin" in drawer or "togglePin" in drawer
    assert "Escape" in drawer
    assert "应用简介" in drawer


def test_approval_stub_mentions_mozi_and_fake_todos():
    src = _read(APPROVAL)
    assert "智能审批中心" in src
    assert "picc" in src
    assert "localhost:5188" in src
    assert "VITE_PICC_EXTERNAL_URL" in src
    assert "返回应用中心" in src


def test_expense_readonly_sample_shell_exists():
    src = _read(EXPENSE)
    assert "费用分析" in src
    assert "APP_ID" in src
    assert 'expense' in src
    assert "开始分析" in src
    assert "executionId" in src or "execution_id" in src
    assert "返回应用中心" in src
    assert "只读" in src
    assert "/api/portal/app-center/apps/" in src
    assert "listExecutions" in src
    assert "近期记录" in src
    assert "功能配置中" in src or "暂不可用" in src
    assert "APP_CENTER_EXPENSE_AGENT_ID" not in src
    assert "P0-0b" not in src
    assert "通道②" not in src
    assert "运行门禁" not in src
    assert "border-blue-600 text-blue-600" in src
    assert "border-emerald-500" not in src
    assert "复制追踪编号" in src or "复制编号" in src
    assert "formatTime(row.created_at)" in src
    # 历史列表主行不得再以 agent_id 面向普通用户
    history_block = src.split('v-else class="rounded-2xl', 1)[-1] if 'v-else class="rounded-2xl' in src else src
    assert "row.agent_id" not in history_block
    api = _read(ROOT / "frontend/src/api/appCenter.ts")
    assert "/executions" in api
    assert "getInvokeResult" in src
    assert "invokeApp" in src
    assert "invoke_timeout" in src
    assert "分析耗时较长，请稍候重试" in src
    assert "INVOKE_POLL" in src
    api_invoke = _read(ROOT / "frontend/src/api/appCenter.ts")
    assert "getInvokeResult" in api_invoke
    assert "invokeApp" in api_invoke
    assert "/invoke" in api_invoke
    assert "/invoke/" in api_invoke


def test_app_center_api_maps_status_badge():
    api = _read(ADMIN_API)
    assert "status_badge?" in api
    assert "resolveStatusBadge" in api
    assert "mapRecordToAppCenterItem" in api
    assert "status !== '停用'" in api or 'status !== "停用"' in api


def test_portal_registers_app_center_api():
    api = _read(ROOT / "app/api/portal/api.py")
    assert "app_center" in api
    assert 'prefix="/app-center"' in api
    endpoint = _read(ROOT / "app/api/portal/endpoints/app_center.py")
    assert '/apps/{app_id}/gate' in endpoint
    assert '/apps/{app_id}/invoke' in endpoint
    assert '/apps/{app_id}/invoke/{execution_id}' in endpoint
    assert "get_invoke_outcome" in endpoint
    assert '/apps/{app_id}/executions' in endpoint
    assert '/apps/{app_id}/external-ticket' in endpoint
    assert '/external-token' in endpoint
    assert "list_executions_for_user" in endpoint
    assert "assert_app_callable" in endpoint
    assert "invoke_app_channel2" in endpoint
    assert "APP_CENTER_CATALOG_CACHE_TTL_SECONDS" in _read(ROOT / "app/core/config.py")
    assert "invalidate_catalog_cache" in _read(ROOT / "app/services/app_center/catalog_store.py")
    assert '/admin/apps' in endpoint
    assert '/apps/{app_id}/runtime' in endpoint
    assert "persist_runtime_enabled" in endpoint
    assert "compute_status_badge" in endpoint
    assert "status_badge" in endpoint


def test_generic_stub_shell_exists():
    src = _read(STUB)
    assert "返回应用中心" in src
    assert "场景应用壳占位" in src


def test_menu_app_center_admin_and_open_manage_nodes():
    open_node = _node("element:app_center:open")
    assert open_node.node_type == menu_seed.NODE_ELEMENT
    assert open_node.parent_code == "menu:app_center"

    admin = _node("menu:app_center_admin")
    assert admin.node_type == menu_seed.NODE_PAGE
    assert admin.parent_code == "group:app_center"
    assert admin.path == "/dashboard/app-center-admin"
    assert admin.permission_code == "menu:app_center_admin"
    assert "AppCenterAdmin" in (admin.active_route_names or "")
    assert "AppCenterAdminDetail" in (admin.active_route_names or "")

    manage = _node("element:app_center:manage")
    assert manage.node_type == menu_seed.NODE_ELEMENT
    assert manage.parent_code == "menu:app_center_admin"

    assert "/dashboard/app-center-admin" in menu_seed.ALLOWED_PAGE_PATHS
    assert "group:app_center" in menu_seed.BUILTIN_GROUP_CODES


def test_admin_seed_migrations_contain_manage_nodes():
    for path in (MYSQL_ADMIN_SEED, PG_ADMIN_SEED):
        sql = _read(path)
        assert "menu:app_center_admin" in sql
        assert "element:app_center:open" in sql
        assert "element:app_center:manage" in sql
        assert "/dashboard/app-center-admin" in sql
        assert "NOT EXISTS" in sql.upper()


def test_top_level_group_migrations():
    for path in (MYSQL_TOP_LEVEL, PG_TOP_LEVEL):
        sql = _read(path)
        assert "group:app_center" in sql
        assert "menu:app_center" in sql
        assert "menu:app_center_admin" in sql
        assert "NOT EXISTS" in sql.upper() or "parent_id" in sql.lower()


def test_router_registers_app_center_admin_with_perm():
    src = _read(ROUTER)
    assert "path: 'app-center-admin'" in src
    assert "name: 'AppCenterAdmin'" in src
    segment = src.split("path: 'app-center-admin'", 1)[1].split("},", 1)[0]
    assert "menu:app_center_admin" in segment


def test_router_registers_app_center_admin_detail():
    src = _read(ROUTER)
    has_camel = "app-center-admin/:appId" in src
    has_snake = "app-center-admin/:app_id" in src
    assert has_camel or has_snake
    assert "AppCenterAdminDetail" in src
    detail_path = "app-center-admin/:appId" if has_camel else "app-center-admin/:app_id"
    segment = src.split(detail_path, 1)[1].split("},", 1)[0]
    assert "menu:app_center_admin" in segment


def test_app_center_admin_list_is_scan_only():
    """B1 后：列表可快捷审核/上下架；运行启停与绑定仍在配置页。"""
    view = _read(ADMIN_VIEW)
    assert "配置" in view
    assert "app-center-admin/" in view or "AppCenterAdminDetail" in view or "name: 'AppCenterAdminDetail'" in view
    assert "操作记录" not in view  # 完整操作记录仍在配置页
    assert "setRuntime" not in view
    assert "setBinding" not in view
    assert "adminReview" in view
    assert "setListing" in view


def test_app_center_admin_detail_wires_governance():
    src = _read(ADMIN_DETAIL)
    # 配置页必须真调治理 API（不能只展示只读字段 / 假交互控件）
    assert "appCenterApi.setRuntime" in src
    assert "appCenterApi.setListing" in src
    assert "appCenterApi.setBinding" in src
    assert "adminListAuditByApp" in src
    assert "40" in src
    assert "loadAudit" in src
    assert "await loadAudit()" in src or "void loadAudit()" in src
    assert "已启用" in src
    assert "已停用" in src
    # 运行开关、上架分段须可点
    assert 'role="switch"' in src
    assert "@click" in src
    assert "toggleRuntime" in src or "setRuntime(" in src
    for status in ("published", "unpublished", "draft"):
        assert status in src
    # 绑定：单行输入 + 保存/解绑
    assert "解绑" in src
    assert "保存" in src or "更换" in src
    assert "v-model" in src
    assert "adminUpdateMeta" in src
    # 谁能打开：人话说明；权限码收入折叠，不假装部门树
    assert "谁能打开" in src
    assert "所有已授权使用应用中心的人都能看到" in src
    assert "只有被单独授权「打开本应用」的人能看到" in src
    assert "角色管理" in src
    assert "open_permission" in src
    assert "给管理员看的技术细节" in src
    assert "通道①" not in src
    assert "通道②" not in src
    assert "分析能力" in src
    for banned in ("部门树", "选择部门", "部门 picker"):
        assert banned not in src
    # 安全核对：本地 checkbox，不落库
    assert 'type="checkbox"' in src
    assert "操作记录" in src
    # 列表不得堆运行启停 / 绑定（审核与上下架允许）
    list_src = _read(ADMIN_VIEW)
    assert "setRuntime" not in list_src
    assert "setBinding" not in list_src


def test_user_mode_menu_exposes_app_center_admin():
    menu = _read(USER_MODE)
    assert 'key: "app-center-admin"' in menu
    assert 'path: "/dashboard/app-center-admin"' in menu
    assert "menu:app_center_admin" in menu
    assert "adminOnly: true" in menu


def test_app_center_admin_register_app_wizard():
    """管理列表提供「登记应用」向导，API 客户端对接 POST /admin/apps。"""
    view = _read(ADMIN_VIEW)
    assert "登记应用" in view
    assert "adminCreateApp" in view
    api = _read(ADMIN_API)
    assert "adminCreateApp" in api
    assert "axios.post" in api
    assert "/api/portal/app-center/admin/apps" in api
    assert "adminGetApp" in api
    assert "adminUpdateMeta" in api
    assert "adminListAuditByApp" in api


def test_app_center_admin_page_lists_and_toggles():
    """管理中心四栏：概览/应用/审核/成员；列表可快捷审核与上下架，配置进详情。"""
    view = _read(ADMIN_VIEW)
    assert "应用管理" in view
    assert "adminListApps" in view
    assert "配置" in view
    assert "审核中心" in view
    assert "数据概览" in view
    assert "用户管理" in view
    assert "adminReview" in view
    assert "adminStats" in view
    assert (
        "app-center-admin/" in view
        or "AppCenterAdminDetail" in view
        or "name: 'AppCenterAdminDetail'" in view
    )
    # 运行启停 / 能力绑定仍在详情页；列表仅 listing + review
    assert "setRuntime" not in view
    assert "setBinding" not in view
    # 工作台密度：概览不做渐变指标卡 / 假柱图
    assert "from-blue-500 to-violet-500" not in view
    assert "状态分布" not in view
    assert "最近操作" in view
    api = _read(ADMIN_API)
    assert "/api/portal/app-center/admin/apps" in api
    assert "/api/portal/app-center/admin/audit" in api
    assert "/api/portal/app-center/admin/stats" in api
    assert "/review" in api
    assert "/runtime" in api
    assert "/listing" in api
    assert "/binding" in api


def test_app_center_proto_b1_b2_storefront_landing():
    """原型 B1/B2：管理 /admin 别名、发布向导、入驻与发现入口。"""
    endpoint = _read(ROOT / "app/api/portal/endpoints/app_center.py")
    assert '/admin/apps/{app_id}/runtime' in endpoint
    assert '/admin/apps/{app_id}/listing' in endpoint
    assert '/admin/apps/{app_id}/binding' in endpoint
    assert '/admin/apps/{app_id}/meta' in endpoint
    assert '/admin/apps/{app_id}/review' in endpoint
    assert '"/apps/publish"' in endpoint or "'/apps/publish'" in endpoint
    assert "/admin/stats" in endpoint

    api = _read(ADMIN_API)
    assert "publishApp" in api
    assert "adminReview" in api
    assert "/apps/publish" in api
    assert "/admin/apps/" in api and "/runtime" in api

    router = _read(ROOT / "frontend/src/router/index.ts")
    assert "AppCenterOnboard" in router
    assert "AppCenterPublish" in router
    assert "app-center-onboard" in router
    assert "app-center-publish" in router

    discover = _read(ROOT / "frontend/src/views/AppCenter.vue")
    assert "发布应用" in discover
    assert "startPublish" in discover
    assert "AppCenterOnboard" in discover or "AppCenterPublish" in discover

    onboard = _read(ROOT / "frontend/src/views/AppCenterOnboard.vue")
    assert "开发者入驻" in onboard
    publish = _read(ROOT / "frontend/src/views/AppCenterPublish.vue")
    assert "发布应用" in publish
    assert "publishApp" in publish
    assert "SSO 免登" in publish


def test_portal_admin_listing_and_binding_endpoints():
    endpoint = _read(ROOT / "app/api/portal/endpoints/app_center.py")
    assert '/apps/{app_id}/listing' in endpoint
    assert '/apps/{app_id}/binding' in endpoint
    assert '/admin/audit' in endpoint
    assert "persist_listing_status" in endpoint
    assert "persist_bound_agent" in endpoint
    assert "list_published_app_records" in endpoint
    assert "AppCenterAuditService" in endpoint
    assert 'action="listing"' in endpoint
    assert 'action="runtime"' in endpoint
    assert 'action="binding"' in endpoint


def test_app_catalog_audit_migrations_exist():
    mysql = _read(ROOT / "db-prod" / "V234-create-app-catalog-audit-logs.sql")
    pg = _read(ROOT / "db-prod-pg" / "V134-create-app-catalog-audit-logs.sql")
    for sql in (mysql, pg):
        assert "ai_app_catalog_audit_logs" in sql
        assert "app_id" in sql
        assert "action" in sql
        assert "CREATE TABLE" in sql.upper()


def test_publish_security_doc_covers_feishu_and_disposable_shells():
    doc = _read(ROOT / "docs" / "release" / "app-center-publish-security.md")
    assert "飞书" in doc
    assert "日抛" in doc or "可替换" in doc
    assert "listing_status" in doc
    assert "审计" in doc
