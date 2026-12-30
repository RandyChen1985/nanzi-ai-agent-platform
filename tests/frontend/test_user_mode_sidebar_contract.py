"""用户模式侧栏的静态契约。

用户模式是「写死的 4 个入口 + 更多」，和动态菜单（/menus/nav）是两条独立路径。
这里把几条容易被后续改动破坏的边界钉住：

1. 定时任务走 /dashboard/my-tasks（只列自己的任务），不能偷偷挂回 menu:task_center，
   否则普通用户点进去会被守卫弹回；
2. 资料库是全站唯一「无权限也保留位置、置灰 + 提示」的入口，其余默认隐藏；
3. 系统管理只给管理员；
4. 模式偏好必须走专用 /ui-mode 端点——全量 PUT 会覆盖掉用户的置顶等偏好。
"""

from __future__ import annotations

from pathlib import Path

import re

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def menu() -> str:
    return _read("frontend/src/constants/userModeMenu.ts")


@pytest.fixture(scope="module")
def sidebar() -> str:
    return _read("frontend/src/components/layout/UserModeSidebar.vue")


@pytest.fixture(scope="module")
def dashboard() -> str:
    return _read("frontend/src/views/Dashboard.vue")


@pytest.fixture(scope="module")
def router_source() -> str:
    return _read("frontend/src/router/index.ts")


@pytest.fixture(scope="module")
def ui_mode_composable() -> str:
    return _read("frontend/src/composables/useUiMode.ts")


def test_menu_keeps_only_four_primary_entries(menu: str) -> None:
    """一级入口固定为：新建会话 / 专家技能连接器 / 定时任务 / 知识库 / 工作空间 / 我的工作台 / 更多。"""
    for key in (
        'key: "new-chat"',
        'key: "experts"',
        'key: "tasks"',
        'key: "library"',
        'key: "workspace"',
        'key: "workbench"',
        'key: "more"',
    ):
        assert key in menu
    # 「我的工作台」位于一级菜单，紧跟在「工作空间」之后、「更多」之前
    assert menu.index('key: "workspace"') < menu.index('key: "workbench"') < menu.index('key: "more"')
    # 助理入口已废弃，不能加回来
    assert 'label: "助理"' not in menu


def test_new_chat_entry_opens_blank_conversation(menu: str) -> None:
    assert 'kind: "new-chat"' in menu
    assert 'path: "/dashboard/chat"' in menu


def test_experts_group_points_at_existing_routes(menu: str) -> None:
    assert 'path: "/dashboard/agent-management"' in menu
    assert 'path: "/dashboard/skills"' in menu
    # 连接器面向用户，落 MCP 工具集页；MCP 服务台留给专业模式
    assert 'path: "/dashboard/mcp"' in menu
    assert 'path: "/dashboard/mcp-service"' not in menu


def test_tasks_entry_does_not_require_task_center_permission(menu: str, router_source: str) -> None:
    """定时任务 = 自己的任务，人人可用；不能挂 menu:task_center。"""
    tasks_block = menu.split('key: "tasks"', 1)[1].split("},", 1)[0]
    assert 'path: "/dashboard/my-tasks"' in tasks_block
    assert "permission" not in tasks_block

    my_tasks_route = router_source.split("name: 'MyTasks'", 1)[1].split("}", 1)[0]
    assert "perm" not in my_tasks_route


def test_library_is_the_only_locked_entry(menu: str) -> None:
    """知识库没权限时置灰而不是消失；其余入口默认隐藏。"""
    assert menu.count('onDenied: "lock"') == 1
    library_block = menu.split('key: "library"', 1)[1].split("},", 1)[0]
    assert 'onDenied: "lock"' in library_block
    assert 'permission: "menu:knowledge_management"' in library_block


def test_user_mode_keeps_system_admin_as_one_admin_only_shortcut(menu: str) -> None:
    """用户模式不放「系统管理」整组，只留一个管理员专用「系统设置」直达。

    历史：这里原来断言 `key: "system" not in menu`，理由是「管理员要看后台就切
    专业模式」。实际用起来那一步很烦——改一个开关要先切模式、再从左侧菜单找。
    现在改成：26 个后台入口仍然不进用户模式，但给一个直达入口兜住高频操作，
    并且 adminOnly + menu:system:config 双保险（见 probe 里的 userHasSystem）。
    """
    # system 只作为「更多」的一个子项出现，不能变成多入口的「系统管理」分组
    assert menu.count('key: "system"') == 1
    system_block = menu.split('key: "system"', 1)[1].split("},", 1)[0]
    assert "adminOnly: true" in system_block
    assert 'path: "/dashboard/system"' in system_block


def test_sidebar_renders_locked_hint_instead_of_navigating(sidebar: str) -> None:
    """置灰项点击只提示，不能跳转（否则会撞上路由守卫被弹回）。"""
    assert "当前账号没有「" in sidebar
    assert 'if (item.locked) {' in sidebar
    assert "emit(\"toast\"" in sidebar


def test_sidebar_lists_conversations_with_total_count(sidebar: str) -> None:
    assert "/api/v1/chat/history" in sidebar
    assert "USER_MODE_TASK_PAGE_SIZE" in sidebar
    assert "会话列表（{{ taskTotal }}）" in sidebar


def test_dashboard_switches_sidebar_by_mode(dashboard: str) -> None:
    assert "UserModeSidebar" in dashboard
    assert "isUserMode" in dashboard
    # 用户模式展开 252、收起 68；专业模式维持原来的折叠宽度
    assert 'if (isUserMode.value) return isCollapsed.value ? "w-[68px]" : "w-[252px]"' in dashboard
    # 专业模式仍然渲染动态菜单
    assert "visibleNavNodes" in dashboard


def test_new_chat_remounts_chat_page_when_already_there(dashboard: str) -> None:
    """已经在聊天页时再点新建会话，必须换 key 重挂载，否则看起来「点了没反应」。"""
    assert "pageReloadToken.value += 1" in dashboard
    assert 'route.name === "AIChat"' in dashboard


def test_ui_mode_is_persisted_through_dedicated_endpoint(ui_mode_composable: str) -> None:
    """切模式单独打 /ui-mode，不能走全量 PUT（会清掉置顶等偏好）。"""
    assert "/api/portal/portal-prefs/ui-mode" in ui_mode_composable
    assert 'ui_mode: mode' in ui_mode_composable


def test_ui_mode_default_follows_role(ui_mode_composable: str) -> None:
    assert 'role.trim().toLowerCase() === "admin" ? "pro" : "user"' in ui_mode_composable


def test_ui_mode_cache_is_scoped_per_user(ui_mode_composable: str) -> None:
    """换号后不能串用上一个账号的模式（和菜单快照同一个坑）。"""
    assert "nanzi_ui_mode:" in ui_mode_composable or "`${CACHE_PREFIX}:${userId" in ui_mode_composable


def test_personal_center_exposes_mode_switch() -> None:
    """入口在左侧子菜单「界面偏好」（方案 B），不再占用 tab 行右侧。"""
    personal = _read("frontend/src/views/PersonalCenter.vue")
    assert "handleSwitchUiMode" in personal
    assert "界面偏好" in personal
    assert 'data-user-sub-tab="preferences"' in personal
    assert 'data-user-panel="preferences"' in personal
    # 方案 A 的分段控件已移除
    assert "items-end justify-between" not in personal

def test_permission_filtering_runs_correctly() -> None:
    """真跑一遍权限过滤（esbuild 打包后在 Node 里执行），而不只是看源码字符串。"""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用，跳过真跑校验")

    probe = ROOT / "tests/frontend/user_mode_menu_probe.cjs"
    result = subprocess.run(
        [node, str(probe)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])

    # 零权限账号：定时任务仍然可见，资料库保留但置灰
    assert payload["tasksAlwaysVisible"] is True
    assert payload["noKbLibraryLocked"] is True
    # 管理员才有系统管理；普通用户给满菜单码也不该出现
    assert payload["adminHasSystem"] is True
    assert payload["userHasSystem"] is False
    # 专家组在用户模式下不挂权限：零权限账号也能看到三个子项
    assert payload["hasExpertsGroup"] is True
    assert payload["partialExperts"] == ["expert", "skill", "connector"]


def test_new_task_opens_a_blank_conversation_not_the_last_one() -> None:
    """「新建会话」必须跳过会话续接，开一条空白会话。

    只重挂载 iframe 是不够的：挂件会按会话指针续接上一次对话。
    `new=1` 由 Dashboard → Chat.vue → iframe URL 一路透传，挂件据此生成新 cid。
    """
    dashboard = _read("frontend/src/views/Dashboard.vue")
    chat = _read("frontend/src/views/Chat.vue")
    embed = _read("frontend/src/views/EmbedChat.vue")

    assert 'new: "1"' in dashboard
    assert "embedQuery.set('new', '1')" in chat
    assert 'query.get("new") === "1"' in embed
    # 与 preview 的临时会话区分：这里要正常落盘
    assert "isForceNewSession" in embed
    assert "generateNewConversation();" in embed


def test_user_mode_lands_on_new_task_after_login() -> None:
    """用户模式登录直接落在「新建会话」，不绕概览/工作台。"""
    login = _read("frontend/src/views/Login.vue")
    router_source = _read("frontend/src/router/index.ts")

    assert "resolveInitialUiMode" in login
    assert "query: { new: '1' }" in login
    # 根路径同样按模式分流
    assert "getCachedUiMode() === 'user' ? '/dashboard/chat' : '/dashboard'" in router_source
    # 守卫兜底必须按菜单快照判断：写死回 chat 时，缺 menu:ai_chat 的账号会自指 NoPermission
    assert "if (getCachedUiMode() === 'user') return resolveUserModeHomePath(menus)" in router_source


def test_user_mode_fallback_does_not_strand_users_without_ai_chat() -> None:
    """没有 menu:ai_chat 的用户模式账号要退到无权限要求的工作台，不能死锁在 NoPermission。"""
    router_source = _read("frontend/src/router/index.ts")

    assert "menus.includes('menu:ai_chat') ? '/dashboard/chat' : '/dashboard/workbench'" in router_source
    # 工作台在路由表里不能带权限码，否则兜底页自身进不去（路由挂在 /dashboard 下，是相对路径）
    workbench = re.search(r"path:\s*'workbench'.{0,300}?\}", router_source, re.S)
    assert workbench, "未找到 /dashboard/workbench 路由定义"
    assert "perm:" not in workbench.group(0)


def test_user_mode_hides_the_top_header_and_moves_actions_to_sidebar() -> None:
    """用户模式不再有右侧顶栏，通知 / 主题 / 退出收进左下角用户卡。"""
    dashboard = _read("frontend/src/views/Dashboard.vue")
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    # 桌面隐藏、移动端保留（否则没有抽屉入口）
    assert 'v-if="showDashboardHeader && (!isUserMode || isMobile)"' in dashboard
    assert '<div v-if="!isUserMode" class="flex items-center space-x-2' in dashboard
    # 三个动作在侧栏底部
    assert 'panel-placement="up"' in sidebar
    assert "emit('toggle-theme')" in sidebar
    assert "emit('logout')" in sidebar
    assert "PortalNotificationBell" in sidebar


def test_notification_panel_can_open_upwards() -> None:
    """侧栏底部空间有限，通知面板必须能向上展开，否则被视口底部切掉。"""
    bell = _read("frontend/src/components/PortalNotificationBell.vue")

    assert "panelPlacement" in bell
    assert "sm:bottom-full" in bell
    assert "sm:mb-2" in bell


def test_experts_group_opens_first_child_on_click() -> None:
    """点「专家·技能·连接器」应直接进专家，而不是只展开、再让用户点一次子项。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")
    menu = _read("frontend/src/constants/userModeMenu.ts")

    assert "expandOpensFirst: true" in menu
    assert "item.expandOpensFirst && !isChildActive(item)" in sidebar
    assert 'emit("navigate", first.path)' in sidebar


def test_user_mode_defaults_to_light_theme() -> None:
    """进入用户模式默认亮色。

    只覆盖「进入」这一次：用户之后在用户模式里手动切深色，刷新不会被拽回亮色，
    所以不能在 ensureUiMode 每次加载时都强制 setTheme。
    """
    ui_mode = _read("frontend/src/composables/useUiMode.ts")
    login = _read("frontend/src/views/Login.vue")

    assert "applyUserModeDefaultTheme" in ui_mode
    assert 'if (mode === "user") applyUserModeDefaultTheme()' in ui_mode
    assert "applyUserModeDefaultTheme()" in login


def test_knowledge_and_workspace_are_siblings(menu: str) -> None:
    """知识库与工作空间是平级入口；工作空间读自己的目录，不挂权限。"""
    library_block = menu.split('key: "library"', 1)[1].split('key: "workspace"', 1)[0]
    assert 'label: "知识库"' in library_block
    assert "资料库" not in menu

    workspace_block = menu.split('key: "workspace"', 1)[1].split("},", 1)[0]
    assert 'path: "/dashboard/workspace"' in workspace_block
    assert "permission" not in workspace_block


def test_more_menu_holds_curated_entries_plus_admin_only_system_config(menu: str) -> None:
    """「更多」收纳不常用入口；其中系统设置只给管理员。

    这里原来断言的是 `key: "system" not in more_block`——那时系统入口只属于
    专业模式的动态菜单。现在反过来：管理员在用户模式下也要能直接改配置，
    否则每改一个开关都得先切专业模式、再从左侧菜单进。
    普通用户没有 menu:system:config，露出来只会被守卫踢回落地页，所以这一项
    同时挂权限码和 adminOnly，两个条件都满足才渲染。
    """
    more_block = menu.split('key: "more"', 1)[1]
    assert 'key: "overview"' in more_block
    assert 'path: "/dashboard"' in more_block
    assert 'key: "memory"' not in more_block
    # 个人中心入口收敛到头像弹层（AccountMenu），侧栏不重复第二份
    assert 'key: "personal"' not in more_block

    # 三个后台入口同一套口径：path + 菜单码 + adminOnly，缺一个就会漏给普通用户
    for key, label, path, perm in (
        ("users", "用户管理", "/dashboard/users", "menu:system:users"),
        ("roles", "角色管理", "/dashboard/roles", "menu:system:roles"),
        ("system", "系统设置", "/dashboard/system", "menu:system:config"),
    ):
        block = more_block.split(f'key: "{key}"', 1)[1].split("},", 1)[0]
        assert f'label: "{label}"' in block
        assert f'path: "{path}"' in block
        assert f'permission: "{perm}"' in block
        assert "adminOnly: true" in block


def test_more_menu_exposes_chat_logs_right_after_token_usage() -> None:
    """用户模式下也能回看自己的聊天日志，入口紧跟「Token 消耗」。

    数据边界在接口层：非管理员走 getChatHistory，只返回本人记录，因此不需要 adminOnly；
    没有 menu:chat_logs 的账号按默认 hide 策略不渲染，点了不会被守卫踢回来。
    """
    menu = _read("frontend/src/constants/userModeMenu.ts")
    more_block = menu.split('key: "more"', 1)[1]

    block = more_block.split('key: "chat_logs"', 1)[1].split("},", 1)[0]
    assert 'label: "聊天日志"' in block
    assert 'path: "/dashboard/chat-logs"' in block
    assert 'permission: "menu:chat_logs"' in block
    assert "adminOnly" not in block

    # 位置：Token 消耗之后、系统概览之前
    assert (
        more_block.index('key: "token"')
        < more_block.index('key: "chat_logs"')
        < more_block.index('key: "overview"')
    )

    # 图标 key 必须同时在用户模式的联合类型里，否则 MenuIcon 只拿到空名退化成默认图标
    icon_union = menu.split("export type UserModeIconKey", 1)[1].split("export interface", 1)[0]
    assert '| "chat_logs"' in icon_union


def test_workspace_page_hides_session_mount_action() -> None:
    """独立页不提供「挂载到会话」：那需要目标会话，只属于聊天抽屉。

    页面本身可以（也应该）在注释里解释为什么没有它，所以断言落在**渲染层**：
    行操作组件必须显式过滤掉 `mount` 这一项。
    """
    actions = _read("frontend/src/components/workspace/WorkspaceRowActions.vue")
    assert 'entry.key !== "mount"' in actions
    # 抽屉里的挂载能力保持原样，不能被这次改动删掉
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "挂载" in drawer


def test_workspace_route_has_no_permission_gate() -> None:
    router_source = _read("frontend/src/router/index.ts")
    route_block = router_source.split("name: 'WorkspaceManage'", 1)[1].split("}", 1)[0]
    assert "perm" not in route_block


def test_force_new_session_is_one_shot_and_yields_to_host_conversation() -> None:
    """`new=1` 只能生效一次。

    它在 iframe URL 上会一直留在挂件实例里。若不清掉，此后宿主每次下发会话 ID
    （点历史会话）都会被它抹掉，表现为「点哪条历史都停在新会话」。
    """
    embed = _read("frontend/src/views/EmbedChat.vue")

    assert "isForceNewSession = false;" in embed
    # 宿主下发会话时让位
    assert "if (!requestedConversationId) {" in embed
    # 采用分支里也把一次性指令作废
    assert "// 宿主明确要某个会话时，「新建」这条一次性指令直接作废" in embed


def test_notification_panel_up_mode_overrides_top() -> None:
    """向上展开时必须把 top 归零（桌面端与移动端皆然）。

    移动端铃铛在用户模式侧栏底部，不能沿用顶栏专用的 `top-[3.25rem]`，否则面板会飞到侧栏最顶上；
    应改为 `bottom-[4.25rem] top-auto` 紧贴底部用户卡上方展开。
    """
    bell = _read("frontend/src/components/PortalNotificationBell.vue")
    assert "notification-panel fixed left-3 right-3 top-[3.25rem]" not in bell
    assert "bottom-[4.25rem] top-auto sm:top-auto sm:bottom-full sm:left-0 sm:right-auto sm:mb-2" in bell
    assert "'top-[3.25rem] sm:top-auto sm:mt-2'" in bell


def test_workspace_page_matches_drawer_capabilities() -> None:
    """独立页要与聊天抽屉的能力对齐（除挂载/本会话目录/画布预览）。"""
    page = _read("frontend/src/views/WorkspaceManage.vue")

    # 新建文件 + 新建文件夹
    assert 'kind: dialog.value === "dir" ? "dir" : "file"' in page
    # 解压
    assert "extractWorkspaceArchive" in page
    assert "isExtractableArchive" in page
    # 复制路径
    assert "copyTextToClipboard" in page
    # 清空回收站
    assert "emptyWorkspaceTrash" in page
    # 拖拽上传
    assert '@drop.prevent="onDrop"' in page
    # 批量选择 + 批量删除
    assert "toggleSelectAll" in page
    assert "askBatchDelete" in page
    # 全目录搜索
    assert "/api/v1/chat/fs/search" in page
    # 类型筛选 / 排序 / 视图切换
    assert "typeFilter" in page and "sortBy" in page and "viewMode" in page
    # 最近文件
    assert "/api/v1/chat/fs/recent-files" in page


def test_overview_item_does_not_prefix_match_every_dashboard_route() -> None:
    """「系统概览」指向 /dashboard 本身，必须精确匹配。

    按前缀匹配的话，停在 /dashboard/token-stats 时它也会点亮，
    侧栏会同时出现「Token 消耗 + 系统概览」两条高亮。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")
    assert 'if (target === "/dashboard" || target === "/dashboard/") return current === "/dashboard"' in sidebar


def test_notification_panel_opens_to_the_right_inside_sidebar() -> None:
    """侧栏底部的通知面板要向右展开：向左会被视口左边裁掉。"""
    bell = _read("frontend/src/components/PortalNotificationBell.vue")
    assert "sm:left-0 sm:right-auto" in bell


def test_workspace_page_uses_shared_hero_silhouette() -> None:
    """工作空间页沿用知识库的 hero 配方（同一套剪影组件），不重画一份。"""
    page = _read("frontend/src/views/WorkspaceManage.vue")
    assert "HeroSilhouette" in page
    assert 'variant="cards"' in page
    assert "hero-surface" in page


def test_workspace_preview_reuses_chat_canvas() -> None:
    """预览必须复用聊天页的画布，不能退化成「新窗口打开原始响应」。

    `/fs/preview` 返回的是原始响应：文本变成纯文本、Office 直接触发下载，
    只有画布才知道怎么渲染 markdown / 代码 / CSV / 文档。
    """
    page = _read("frontend/src/views/WorkspaceManage.vue")

    assert "ChatCanvas" in page
    assert "buildWorkspaceCanvasPayload" in page
    # 不能再走裸 window.open
    assert 'window.open(url, "_blank", "noopener")' not in page
    # 必须经 useWorkspaceCanvas 解析 canvas:// 协议后再交给画布，
    # 否则画布拿到的只是一串 `canvas://file?path=...`，什么都渲染不出来
    assert "useWorkspaceCanvas" in page
    assert "void handleOpenCanvas(buildWorkspaceCanvasPayload(" in page
    assert ':data="canvasData"' in page
    assert ':visible="canvasVisible"' in page


def test_only_the_active_group_stays_expanded() -> None:
    """路由变化时，其他分组要收起。

    之前只写 `expanded[key] = true`、从不置回 false：点开过「更多」之后再点定时任务，
    那一组会一直挂在下面，看起来像「点别的菜单把更多也展开了」。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "const containsCurrent = item.children.some((child) => pathMatches(path, child.path))" in sidebar
    assert "expanded[item.key] = containsCurrent" in sidebar
    # 「更多」里挂着指向 /dashboard 的「系统概览」：分组判断若按前缀匹配，
    # 任意 /dashboard/* 都算命中，「更多」就永远展开。
    assert "function pathMatches(current: string, target?: string): boolean" in sidebar
    assert 'if (target === "/dashboard" || target === "/dashboard/") return current === "/dashboard"' in sidebar


def test_professional_mode_defaults_to_dark_theme() -> None:
    """切到专业模式要回到深色。

    这是平台原本的视觉；用户模式的亮色是简化布局的配套。
    两条路（切换 + 登录落地）都要覆盖，否则从用户模式切过去会停在亮色。
    每个模式还会记住自己上一次的主题：用户模式里手动切过深色，切回来仍是深色。
    """
    ui_mode = _read("frontend/src/composables/useUiMode.ts")
    login = _read("frontend/src/views/Login.vue")

    assert "export function applyProModeDefaultTheme" in ui_mode
    assert 'return readModeTheme(mode) ?? (mode === "user" ? "light" : "dark")' in ui_mode
    assert "else applyProModeDefaultTheme()" in ui_mode
    assert "applyProModeDefaultTheme()" in login


def test_user_mode_sidebar_can_collapse() -> None:
    """用户模式的侧栏要能真的收起，而不是只有原型里的一个箭头。

    收起后：宽度 252→68、只留图标、任务列表与用户卡文字隐藏；
    分组没有空间展开，点一下直接进第一个子项。
    """
    dashboard = _read("frontend/src/views/Dashboard.vue")
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert 'if (isUserMode.value) return isCollapsed.value ? "w-[68px]" : "w-[252px]"' in dashboard
    assert ':collapsed="isCollapsed && !isMobile"' in dashboard
    assert '@toggle-collapse="toggleSidebar"' in dashboard

    assert "emit('toggle-collapse')" in sidebar
    assert "if (props.collapsed) {" in sidebar
    assert '<span v-if="!collapsed" class="min-w-0 flex-1 truncate">{{ item.label }}</span>' in sidebar
    assert 'v-show="!collapsed && expanded[item.key] !== false"' in sidebar


def test_collapsed_sidebar_keeps_a_way_back() -> None:
    """收起后必须有展开入口。

    折叠按钮自己在 `v-if="!collapsed"` 里，收起来就一起消失了；
    没有别的入口（用户模式桌面把顶栏的折叠按钮也藏了），等于只能刷新页面才能回来。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert 'title="展开侧栏"' in sidebar
    assert 'aria-label="展开侧栏"' in sidebar


def test_task_list_pages_in_eight_and_loads_on_scroll() -> None:
    """任务列表首屏 8 条，滚到底部自动补一页；不再跳去聊天页看全部。"""
    menu = _read("frontend/src/constants/userModeMenu.ts")
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "USER_MODE_TASK_PAGE_SIZE = 8" in menu
    assert "const loadMoreTasks = async () =>" in sidebar
    assert '@scroll.passive="onScroll"' in sidebar
    assert "el.scrollTop + el.clientHeight >= el.scrollHeight - 48" in sidebar
    # 「查看全部会话」跳转已移除
    assert "查看全部会话" not in sidebar
    assert "已加载全部会话" in sidebar


def test_workspace_rows_open_on_double_click() -> None:
    """双击行/卡片打开：目录进去、文件开预览。

    列表视图里文件名对文件是不可点的，「⋯」菜单又要点两层，
    双击是最直接的「打开」手势。
    """
    page = _read("frontend/src/views/WorkspaceManage.vue")

    assert 'const openItem = (item: FsItem) => {' in page
    # 列表视图：整行双击打开
    assert '@dblclick="openItem(item)"' in page
    # 卡片视图：目录单击即进入（触屏友好），文件才用双击开预览
    assert '@dblclick.stop="item.is_dir ? undefined : openItem(item)"' in page
    assert '@click="item.is_dir ? navigate(item.path) : undefined"' in page
    assert "if (item.is_dir) {" in page


def test_switching_to_user_mode_falls_back_when_page_is_unreachable() -> None:
    """切到用户模式时，若当前页不在用户菜单里，回落到新建会话页。

    典型场景：在专业模式的「用户管理」页切模式，用户模式根本没有那个入口，
    停在原页面会让侧栏里「找不到自己」。
    """
    menu = _read("frontend/src/constants/userModeMenu.ts")
    dashboard = _read("frontend/src/views/Dashboard.vue")

    assert "export function collectUserModePaths(" in menu
    assert "collectUserModePaths()" in dashboard
    assert "if (!stillReachable) router.replace(\"/dashboard/chat\");" in dashboard


def test_task_list_has_keyword_search() -> None:
    """任务列表要能搜索。

    滚动加载解决的是"翻得到"，解决不了"找得到"——839 条会话靠滑是不现实的。
    搜索复用 /chat/history 的 keyword 参数，与分页、滚动加载共用同一条加载链路。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "const taskSearchOpen = ref(false)" in sidebar
    assert "const taskKeyword = ref" in sidebar
    assert "if (keyword) params.keyword = keyword" in sidebar
    assert "没有匹配的会话" in sidebar


def test_workspace_page_is_left_aligned() -> None:
    """工作空间内容靠左、铺满，不居中也不限宽。

    居中（mx-auto）在侧栏收起成 68px 后会把富余宽度全堆到左侧，
    表现为"折叠之后多出一大块空白"。
    另外根容器不许再带 `max-w-[1200px]`：宽屏上右侧会空出一截，
    和同级的知识库页（根容器铺满）并排看就是"一个铺满一个缩着"。
    """
    page = _read("frontend/src/views/WorkspaceManage.vue")

    assert 'class="relative flex h-full w-full flex-col' in page
    assert "relative mx-auto flex h-full w-full" not in page
    # 只看根容器的类名：注释里会提到历史写法，不能按全文出现即判失败
    assert "flex h-full w-full max-w-" not in page


def test_experts_group_is_open_in_user_mode_only() -> None:
    """专家/技能/连接器在用户模式放开，专业模式仍按 menu:* 控制。

    三者的路由 meta.perm 保留（专业模式用），另加 `userModeAllowed`；
    守卫只在「用户模式 + 该标记」时跳过权限检查。
    """
    menu = _read("frontend/src/constants/userModeMenu.ts")
    router_source = _read("frontend/src/router/index.ts")

    experts_block = menu.split('key: "experts"', 1)[1].split('key: "tasks"', 1)[0]
    assert "permission" not in experts_block

    assert "userModeAllowed: true" in router_source
    assert router_source.count("userModeAllowed: true") == 3
    assert "const userModePass = Boolean(to.meta.userModeAllowed) && resolveInitialUiMode() === 'user'" in router_source
    # 专业模式的口径没有变：perm 还在
    assert "perm: 'menu:agent_management', userModeAllowed: true" in router_source
    assert "perm: 'menu:skills_management', userModeAllowed: true" in router_source
    assert "perm: 'menu:mcp_management', userModeAllowed: true" in router_source


def test_submenu_items_carry_icons() -> None:
    """子菜单项要有图标。

    缩进从 41px 收到 30px 给图标留位，图标 15px；没有图标时这一级只剩缩进，
    在长列表里很难一眼分辨「这是专家还是技能」。
    """
    menu = _read("frontend/src/constants/userModeMenu.ts")
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    # 三个专家子项 + 更多里的六项
    for key in ('"expert"', '"skill"', '"connector"', '"workbench"', '"token"',
                '"overview"', '"users"', '"roles"', '"system"'):
        segment = menu.split(f"key: {key}", 1)[1].split("}", 1)[0]
        assert "icon:" in segment, f"{key} 缺少图标"

    assert 'v-if="child.icon"' in sidebar
    assert 'class="h-[15px] w-[15px] flex-shrink-0 opacity-85"' in sidebar
    assert "pb-1 pl-[30px]" in sidebar


# ---------------------------------------------------------------------------
# 第二轮打磨：会话同步、置顶/分享/删除、失败态、竞态、分组与主题记忆
# ---------------------------------------------------------------------------


def test_locked_entry_stays_clickable_for_hint() -> None:
    """置灰入口不能用 `disabled`。

    disabled 的 button 在浏览器里不派发 click，`onItemClick` 里的 toast 分支
    就永远不可达——「点击提示联系管理员」只是写了代码，用户点了没反应。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert ':disabled="item.locked"' not in sidebar
    assert ':disabled="child.locked"' not in sidebar
    assert ':aria-disabled="item.locked ? \'true\' : undefined"' in sidebar
    assert 'emit("toast", lockedHint(item.label), "warning")' in sidebar


def test_task_list_survives_load_failure() -> None:
    """接口失败不能伪装成「还没有会话」。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "const loadError = ref(false)" in sidebar
    assert "loadError.value = true" in sidebar
    assert "会话列表加载失败。" in sidebar
    assert "点此重试" in sidebar
    # 失败时保留旧列表，不能清空
    failed_branch = sidebar.split("} catch {", 2)[1]
    assert "tasks.value = []" not in failed_branch


def test_task_requests_are_serialized() -> None:
    """搜索 / 分页要有请求序号：慢响应不能覆盖新关键词的结果。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "let loadSerial = 0" in sidebar
    assert "const serial = ++loadSerial" in sidebar
    assert "if (serial !== loadSerial) return" in sidebar


def test_task_list_is_grouped_and_uses_relative_time() -> None:
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert '["today", "今天"]' in sidebar
    assert '["yesterday", "昨天"]' in sidebar
    assert '["earlier", "更早"]' in sidebar
    assert "const formatTaskTime = (value?: string): string =>" in sidebar
    assert 'return "昨天"' in sidebar
    assert "getFullYear() === now.getFullYear()" in sidebar


def test_task_row_offers_pin_share_delete() -> None:
    """任务行要能管理会话：置顶 / 分享 / 删除（重命名暂无接口）。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "usePinnedConversations({ client: axios })" in sidebar
    assert "ShareConversationDialog" in sidebar
    assert "ConfirmModal" in sidebar
    assert "/api/v1/chat/history/batch-delete" in sidebar
    assert "取消置顶" in sidebar
    assert "分享" in sidebar
    assert "删除" in sidebar


def test_pinned_sessions_are_loaded_and_merged() -> None:
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "pinnedApi.load()" in sidebar
    assert 'key: "pinned"' in sidebar
    assert 'title: "置顶"' in sidebar
    # 置顶项优先用当前列表里的实时数据，列表没有时退回快照
    assert "entry.title || \"未命名对话\"" in sidebar


def test_menu_and_task_list_scroll_independently() -> None:
    """菜单固定、任务区独立滚动：任务多时菜单不能被一起滚走。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    menu_index = sidebar.index('ref="menuScrollRef"')
    task_index = sidebar.index('ref="scrollRef"')
    assert menu_index < task_index
    assert 'class="min-h-[9rem] flex-1 overflow-y-auto px-2.5 pb-3 custom-scrollbar"' in sidebar


def test_new_chat_highlight_requires_no_active_conversation() -> None:
    """「新建会话」只在聊天页且没有打开会话时高亮。

    否则点开历史会话后它和当前任务同时亮，用户分不清自己在哪个会话里。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "const isNewChatActive = computed(" in sidebar
    assert '!String(props.activeConversationId || "")' in sidebar
    assert "isItemActive(item)" in sidebar


def test_collapsed_sidebar_keeps_actions() -> None:
    """收起成 68px 后仍要能看通知、切主题、退出登录。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    collapsed_block = sidebar.split('<template v-if="collapsed">', 1)[1].split("</template>", 1)[0]
    assert "PortalNotificationBell" in collapsed_block
    assert 'emit(\'toggle-theme\')' in collapsed_block
    assert 'emit(\'logout\')' in collapsed_block


def test_user_card_shows_role_instead_of_handle() -> None:
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "const roleLabel = computed(" in sidebar
    assert '"管理员" : "普通用户"' in sidebar
    assert "{{ roleLabel }}" in sidebar


def test_task_page_size_adapts_to_viewport() -> None:
    menu = _read("frontend/src/constants/userModeMenu.ts")
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert "export function computeUserModeTaskPageSize" in menu
    assert "USER_MODE_TASK_PAGE_SIZE_MAX = 20" in menu
    assert "computeUserModeTaskPageSize(window.innerHeight)" in sidebar
    assert 'window.addEventListener("resize", handleResize)' in sidebar


def test_mobile_drawer_hides_collapse_button() -> None:
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert 'v-if="!mobile"' in sidebar
    assert "mobile?: boolean" in sidebar


def test_empty_state_offers_new_chat_button() -> None:
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert 'v-if="taskKeyword.trim()">没有匹配的会话。' in sidebar
    assert ">新建会话</button>" in sidebar


def test_search_also_matches_agent_name() -> None:
    """搜「周报助手」也要能找到会话，而不是只能搜提问正文。"""
    service = _read("app/services/ai/history_query.py")

    assert "def agent_name_matching_clause" in service
    assert "AIAgent.name.like(pattern)" in service
    assert "AIAgent.display_name.like(pattern)" in service
    assert "agent_name_matching_clause(pattern, turn)" in service
    assert "agent_name_matching_clause(pattern)," in service


def test_theme_is_remembered_per_mode() -> None:
    """每个模式记住自己上次的主题，切回来不再被默认值覆盖。"""
    ui_mode = _read("frontend/src/composables/useUiMode.ts")

    assert "const THEME_CACHE_PREFIX" in ui_mode
    assert "export function rememberThemeForMode" in ui_mode
    assert "rememberThemeForMode(previous)" in ui_mode
    assert 'return readModeTheme(mode) ?? (mode === "user" ? "light" : "dark")' in ui_mode
    # 同值切换直接返回：不要因为「再点一次当前模式」把主题重置
    assert "if (previous === mode) return true" in ui_mode


def test_widget_reports_active_conversation_to_host() -> None:
    """挂件 → 宿主：会话建立/切换后把 conversation_id 同步出去。"""
    embed = _read("frontend/src/views/EmbedChat.vue")
    host_bridge = _read("frontend/src/composables/embed/useEmbedHostBridge.ts")
    chat = _read("frontend/src/views/Chat.vue")

    assert "useEmbedHostBridge(" in embed
    assert 'postMessageToHost({ type: "CONVERSATION_ACTIVE", conversation_id: target })' in host_bridge
    assert "CONVERSATION_ACTIVE" in chat
    assert "const syncActiveConversationToUrl = (conversationId: unknown) =>" in chat
    assert "skipNextQueryInit = true" in chat
    assert "delete nextQuery.new" in chat


def test_sidebar_refreshes_when_host_conversation_changes() -> None:
    """宿主 URL 换了会话：新会话要自动进列表，但自己点开的那条不重复拉取。"""
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert 'String(route.query.conversation_id || "")' in sidebar
    assert "selfOpenedConversationId" in sidebar
    assert "void loadTasks()" in sidebar


def test_workbench_icon_is_not_the_more_group_icon(menu: str) -> None:
    """「更多」和「我的工作台」不能共用同一个图标，否则看着像同一个分组。"""
    more_icon = "widget"
    assert f'key: "more",\n    label: "更多",\n    icon: "{more_icon}"' in menu
    workbench_block = menu.split('key: "workbench"', 1)[1].split("},", 1)[0]
    assert 'label: "我的工作台"' in workbench_block
    assert 'icon: "rectangle_stack"' in workbench_block
    assert 'path: "/dashboard/workbench"' in workbench_block
    assert '"rectangle_stack"' in menu
    # 图标 key 必须在 UserModeIconKey 的白名单里，否则类型/渲染都会回落
    assert '| "rectangle_stack"' in menu


def test_new_conversation_refreshes_task_list_on_stream_end() -> None:
    """新建会话后任务列表要自己出现：挂件流结束重报会话 → 宿主转发 → 侧栏补刷。"""
    chat = _read("frontend/src/views/Chat.vue")
    embed = _read("frontend/src/views/EmbedChat.vue")
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    # 挂件：本轮结束再报一次（URL 不变时也要让宿主知道；主发送流已抽至 useEmbedSendMessage）
    embed_send = _read("frontend/src/composables/embed/useEmbedSendMessage.ts")
    assert "useEmbedSendMessage(" in embed
    assert "本轮结束：把当前会话再报一次给宿主" in embed_send
    assert 'options.postMessageToHost({' in embed_send
    assert 'type: "CONVERSATION_ACTIVE"' in embed_send
    assert 'conversation_id: options.conversationId.value' in embed_send

    # 宿主：把会话活跃事件转成窗口事件（同源页面内可订阅）
    assert "nanzi:conversation-active" in chat
    assert "new CustomEvent('nanzi:conversation-active'" in chat

    # 侧栏：监听 + 按 id 补刷，找到就停
    assert 'window.addEventListener("nanzi:conversation-active", onConversationActive)' in sidebar
    assert "refreshTasksForConversation" in sidebar
    assert "attempt >= 3" in sidebar


def test_group_header_does_not_highlight_with_active_child(sidebar: str) -> None:
    """分组只负责展开/收起：子项选中时父项不跟着高亮，否则一屏两个「选中」。"""
    assert "navItemClass(item, false)" in sidebar
    assert "navItemClass(item, isChildActive(item))" not in sidebar
    # 子项选中仍要高亮
    assert "navSubClass(isActive(child.path), child.locked)" in sidebar


def test_conversation_list_has_manual_refresh(sidebar: str) -> None:
    """会话列表要能手动刷新：用户想「看看有没有新会话」时不必刷新整页。"""
    assert 'aria-label="刷新会话列表"' in sidebar
    assert '@click="refreshTasks"' in sidebar
    # 刷新期间按钮禁用 + 图标旋转，避免重复点击与「点了没反应」
    assert ':disabled="refreshingTasks"' in sidebar
    assert "refreshingTasks ? 'animate-spin' : ''" in sidebar
    # 任务列表与置顶一起刷新，否则置顶块会停在旧数据
    assert "await Promise.all([loadTasks(), pinnedApi.load()])" in sidebar
    # 内网请求太快时也要有可见反馈
    assert "const remain = 500 - (Date.now() - startedAt)" in sidebar


def test_task_row_time_hugs_right_and_yields_to_actions(sidebar: str) -> None:
    """时间贴右边缘，鼠标移上来淡出把位置让给操作按钮。"""
    # hover 时时间淡出（仅 sm+，移动端没有 hover，时间保持可见）
    assert "sm:group-hover/item:opacity-0" in sidebar
    # 操作按钮改成同层绝对定位：不再占宽度，时间才贴得到右边缘
    assert 'class="absolute right-1 top-1/2 flex h-5 w-5 -translate-y-1/2' in sidebar
    # 行容器需要 relative 才能挂住绝对定位按钮
    assert 'class="group/item relative"' in sidebar
    # 小屏按钮常显，行按钮留出位置，文字不被压到按钮下面
    assert "px-2.5 pr-7 text-left text-sm transition-colors sm:pr-2.5" in sidebar


def test_conversation_list_supports_filters(sidebar: str) -> None:
    """会话列表支持来源 / 智能体 / 状态 / 时间筛选，面板与聊天页共用同一组件。"""
    # 面板复用的是历史页那套组件，条件不会两边漂移
    assert "ConversationFilterPanel" in sidebar
    # 筛选参数由公共工具生成，后端 /history 已支持这些字段
    assert "buildHistoryFilterParams(taskFilters.value)" in sidebar
    # 触发按钮与激活条件回显：筛完要看得见自己筛了什么
    assert 'aria-label="筛选会话"' in sidebar
    assert "activeFilterChips" in sidebar
    assert "@click.stop=\"removeTaskFilter(chip.key)\"" in sidebar
    # 浮层用 teleport + fixed，避免被侧栏滚动容器裁剪
    assert "<Teleport to=\"body\">" in sidebar
    assert "data-conversation-filter-panel" in sidebar
    # 智能体列表懒加载，拉不到也不影响其它条件
    assert "agentApi.listAllowedAgents()" in sidebar


def test_filter_panel_closes_on_outside_pointer_down(sidebar: str) -> None:
    """点外部必须能收起筛选浮层。

    判定挂在**捕获阶段**：侧栏里的筛选 chips、会话行的「⋯」都带 `@click.stop`
    （点它们不该触发外层动作），冒泡阶段的 click 根本到不了 document，
    浮层就会一直悬在页面上——表现就是「点了别处没反应」。
    """
    assert 'document.addEventListener("pointerdown", onFilterPanelOutsidePointerDown, true)' in sidebar
    assert 'document.removeEventListener("pointerdown", onFilterPanelOutsidePointerDown, true)' in sidebar
    # 面板与漏斗按钮内部不关（按钮的 click 还要负责开合）
    assert 'closest("[data-conversation-filter-panel]")' in sidebar
    assert "filterButtonRef.value?.contains(target)" in sidebar
    # target 可能是 document / window（点滚动条、点 html 外沿），不能直接调 closest
    assert "target instanceof Node" in sidebar
    assert "target instanceof Element" in sidebar
    # 关闭判定不能再依赖冒泡阶段的 click
    click_handler = sidebar.split("const onDocumentClick = (event: MouseEvent) => {", 1)[1].split("}", 1)[0]
    assert "filterPanelOpen" not in click_handler


def test_filter_panel_closes_on_escape_and_route_change(sidebar: str) -> None:
    """Esc 与换页都要收起浮层：它 teleport 在 body 上，不属于任何路由。"""
    assert 'event.key !== "Escape"' in sidebar
    route_watch = sidebar.split("watch(() => route.path", 1)[1].split("})", 1)[0]
    assert "filterPanelOpen.value = false" in route_watch


def test_filter_panel_has_backdrop_so_iframe_clicks_close_it(sidebar: str) -> None:
    """点外部要真的生效，必须有一层遮罩。

    用户模式的主工作区是全屏 `<iframe>`（Chat.vue）。点进去时主文档收不到
    pointerdown / keydown，`document` 上的判定形同虚设——浮层会一直挂着，
    或者在 iframe 上点哪都没反应。遮罩铺满视口、层级压在面板下面，
    点它（包括 iframe 覆盖的区域）就能收起。
    """
    assert "data-conversation-filter-backdrop" in sidebar
    # 遮罩必须在面板(z-[80])之下，否则会挡住面板里的筛选操作
    assert 'z-[75]' in sidebar
    # 遮罩与面板同一开关：不能出现「有面板没遮罩」或反之
    assert sidebar.count('v-if="filterPanelOpen"') >= 2
    backdrop = sidebar.split("data-conversation-filter-backdrop", 1)[1].split("/>", 1)[0]
    assert "pointerdown" in backdrop


def test_menu_scroll_area_signals_more_content_below() -> None:
    """菜单区仍要能提示「下面还有」，但只在真的装不下时才滚动。

    真实翻车：菜单区曾经死锁 52vh，加完「系统设置」后自己也漏看过——「更多」展开的
    子项落到滚动条之外，那里没有任何视觉线索，看起来就像菜单只有这么多。

    现在菜单区按内容自然高度铺开（展开「更多」时整组可见，会话列表让位、下移），
    只有窗口矮到会话列表已经顶到 min-h、菜单区被迫滚动时才需要渐隐提示。
    所以这里锁四件事：不再写死 52vh、溢出判据仍在、渐隐仍只在真有溢出时显示、
    展开后会把新出现的子项滚进视野。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    # 不再写死高度：菜单区撑开、会话列表让位
    assert "max-h-[52vh]" not in sidebar
    assert 'class="relative flex min-h-0 px-2.5"' in sidebar
    assert 'class="min-h-0 w-full overflow-y-auto custom-scrollbar"' in sidebar

    # 滚动容器可定位、可观察
    assert 'ref="menuScrollRef"' in sidebar
    assert '@scroll.passive="updateMenuOverflow"' in sidebar

    # 判据：还有内容在下面才显示
    assert 'menuOverflowBelow.value = el.scrollHeight - el.scrollTop - el.clientHeight > 4' in sidebar
    assert 'v-show="menuOverflowBelow"' in sidebar
    # 纯视觉：不能挡住「更多」组最后一项的点击
    assert "pointer-events-none absolute inset-x-2.5 bottom-0 h-8 bg-gradient-to-t" in sidebar

    # 展开分组只改内部高度，scroll 事件不会触发，必须用 ResizeObserver 补；
    # 容器自身被压缩时尺寸会变，所以两个都要观察
    assert "new ResizeObserver(() => updateMenuOverflow())" in sidebar
    assert "menuResizeObserver.observe(nav)" in sidebar
    assert "menuResizeObserver.observe(menuScrollRef.value)" in sidebar
    assert "menuResizeObserver?.disconnect()" in sidebar

    # 展开后把这一组的子项滚进视野，否则点了「更多」还是看不到最后一项
    assert ':data-group-body="item.key"' in sidebar
    assert "revealGroupBody(item.key)" in sidebar


def test_sidebar_relies_on_the_global_scrollbar_contract() -> None:
    """侧栏不再自己写滚动条样式，统一交给 style.css。

    真实翻车：模板两处都挂着 `custom-scrollbar`，但组件没有 style 块、全局也没有
    定义——类名是空的，滚动条退回浏览器原生渲染。暗色侧栏（#0b0f19）上就是右侧
    一大条灰：原生轨道浅色底 + 深灰滑块 + 整条常显，还把会话列表挤窄一截。

    现在口径收敛到全局唯一一份（见 test_scrollbar_style_contract.py）：
    平时完全不显示、鼠标进入滚动区才显形。这里只守两件事——模板仍挂着这个类，
    组件自己别再抄一份（scoped 特异性更高，会把全局口径顶掉）。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    assert ".custom-scrollbar::-webkit-scrollbar" not in sidebar
    assert "scrollbar-color:" not in sidebar
    # 两段滚动区（菜单区 + 会话列表）仍须挂着类名，全局样式才落得下去
    assert sidebar.count("custom-scrollbar") == 2


def test_task_group_headers_show_counts() -> None:
    """分组标题带数量计数：和聊天页历史面板（ChatHistorySidebar）同一套口径。

    会话多起来只有分组标题时，看不出「今天到底几条」——只能靠滚动条估。
    数字取 `section.items.length`（即已加载条数，侧栏是分页加载的），
    浅色/深色侧栏各一套胶囊配色。
    """
    sidebar = _read("frontend/src/components/layout/UserModeSidebar.vue")

    header = sidebar.split('<p\n            class="flex items-center gap-1.5 px-2.5 pb-1 pt-2', 1)
    assert len(header) == 2, "未找到带计数胶囊的分组标题容器"
    block = header[1].split("</p>", 1)[0]

    assert "{{ section.title }}" in block
    assert "{{ section.items.length }}" in block
    # 圆角胶囊 + 深浅两套配色
    assert "rounded-full" in block
    assert "bg-slate-100 text-slate-500" in block
    assert "bg-white/[0.07]" in block
    # 计数是「已加载条数」：悬停时说明清楚，别让人误以为是分组总数
    assert "已加载 ${section.items.length} 条" in block
