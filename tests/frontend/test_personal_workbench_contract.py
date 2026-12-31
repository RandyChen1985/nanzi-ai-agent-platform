import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_workbench_composable_uses_one_aggregate_endpoint_and_keeps_stale_data():
    source = _read("frontend/src/composables/useWorkbenchHome.ts")

    assert '"/api/portal/workbench/home"' in source
    assert "payload.value = next" in source
    assert "payload.value = null" not in source
    assert "工作台暂时无法更新，已保留最近一次成功内容。" in source
    assert "refreshing" in source
    assert "silent" in source
    assert "stableSnapshot" in source
    assert "generated_at" in source
    for fragment in ("loading", "error", "refresh"):
        assert fragment in source


def test_workbench_page_supports_customizable_12col_grid_and_widgets():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    attention_bundle = _read("frontend/src/components/workbench/WorkbenchAttentionBundle.vue")
    embed_widget = _read("frontend/src/components/workbench/WorkbenchEmbedWebWidget.vue")
    shared_file = _read("frontend/src/views/SharedFile.vue")

    # 三种 mode 都要有对应呈现：待处理 / 安静态一行提示 / 新用户引导
    assert 'payload.value?.mode === "quiet"' in page
    assert 'payload.value?.mode === "new_user"' in page
    assert "今天没有待处理事项" in attention_bundle
    assert "欢迎使用 ${branding.product_name" in page
    assert "浏览场景包" in page

    # 方案 A：12 栏自由网格画布 + 组件库抽屉 + 配置抽屉 + 多视图页签
    assert "WorkbenchCanvas" in page
    assert "WorkbenchCatalogDrawer" in page
    assert "WorkbenchWidgetConfigDrawer" in page
    assert "workbench-customize-btn" in page
    assert "md:grid-cols-12" in canvas
    assert "WorkbenchResourceGrid" in canvas
    assert "WorkbenchFeed" in canvas
    assert "WorkbenchKpiWidget" in canvas
    assert "WorkbenchReportChartWidget" in canvas
    assert "WorkbenchEmbedWebWidget" in canvas
    assert "WorkbenchQuickAskWidget" in canvas
    assert "WorkbenchQuickLinksWidget" in canvas
    assert "WorkbenchNotesWidget" in canvas
    assert "WorkbenchAttentionBundle" in canvas

    # 嵌入网页组件必须启用 sandbox 隔离与超时降级兜底，分享页支持 ?embed=1 纯净模式
    assert "sandbox=" in embed_widget
    assert "X-Frame-Options" in embed_widget
    assert "embed=1" in embed_widget
    assert "sanitizeDisplayUrl" in embed_widget
    assert "isWorkbenchEmbed" in shared_file

    # AI 快捷提问与 KPI 追问必须通过 Chat.vue 识别的 portal_question 传参
    assert "portal_question:" in page
    assert 'portal_action: "send"' in page

    # 编辑态拖拽必须跳过表单输入元素，避免吞掉卡片内待办/输入框交互
    assert "input, textarea, select, button, a" in canvas

    # 二期 12 款扩展组件全部接入画布，且 Markdown 卡片禁止 v-html 注入
    for comp in (
        "WorkbenchMultiKpiWidget",
        "WorkbenchKbSearchWidget",
        "WorkbenchWorkspaceRecentWidget",
        "WorkbenchTaskRunnerWidget",
        "WorkbenchTokenQuotaWidget",
        "WorkbenchMetricAlertWidget",
        "WorkbenchScenarioLauncherWidget",
        "WorkbenchInboxWidget",
        "WorkbenchConnectorHealthWidget",
        "WorkbenchMemoryPinWidget",
        "WorkbenchMarkdownNoteWidget",
        "WorkbenchFocusCountdownWidget",
    ):
        assert comp in canvas
    assert "pinShareToWorkbench" in page
    assert "v-html" not in _read("frontend/src/components/workbench/WorkbenchMarkdownNoteWidget.vue")
    # 关键二期组件字段契约与后端 Schema 对齐
    assert "task.status === 1" in _read("frontend/src/components/workbench/WorkbenchTaskRunnerWidget.vue")
    assert "sub.status === 1" in _read("frontend/src/components/workbench/WorkbenchMetricAlertWidget.vue")
    ws_recent = _read("frontend/src/components/workbench/WorkbenchWorkspaceRecentWidget.vue")
    assert "file.mtime" in ws_recent
    assert "/api/v1/chat/fs/list" in ws_recent
    assert '"/api/v1/fs/list"' not in ws_recent
    assert "isTeamRootEntry" in ws_recent
    connector = _read("frontend/src/components/workbench/WorkbenchConnectorHealthWidget.vue")
    assert "srv.server_name" in connector
    assert "srv.last_probe_status" in connector
    assert "dsData.stale === true" in connector
    assert "/api/portal/ragflow/health" not in connector
    assert "c.label" in _read("frontend/src/components/workbench/WorkbenchScenarioLauncherWidget.vue")
    # 嵌入分享配置抽屉支持直选工作空间文件/目录（自动创建私密实时分享）+ 多行富信息下拉
    config_drawer = _read("frontend/src/components/workbench/WorkbenchWidgetConfigDrawer.vue")
    assert "workbench-workspace-picker" in config_drawer
    assert "createFileShare" in config_drawer
    assert "/api/v1/chat/fs/list" in config_drawer
    assert "workbench-share-picker-trigger" in config_drawer
    assert "workbench-share-picker-menu" in config_drawer
    assert "formatShareFolder" in config_drawer
    assert "formatShareDateTime" in config_drawer
    assert "item.rel_path" in config_drawer
    # 模板库扩充至 8 套并接入可视化 12 栏实时预览弹窗
    catalog_src = _read("frontend/src/constants/workbenchCatalog.ts")
    for preset_key in ("classic", "mixed", "bi", "research", "ops", "focus", "showcase", "blank"):
        assert f'key: "{preset_key}"' in catalog_src
    assert "WorkbenchNewViewModal" in page
    new_view_modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")
    assert "workbench-preset-preview-stage" in new_view_modal
    assert "buildPresetWidgets" in new_view_modal
    # 卡片底边拖拽调高度 + 紧凑行跨度排布（高卡旁可叠放多张矮卡）
    assert "md:grid-flow-dense" in canvas
    assert "workbench-height-resize-handle" in canvas
    assert "startHeightResize" in canvas
    assert "setWidgetHeight" in page
    assert "customHeightPx" in embed_widget

    # 三类活动合并成一条时间线，不再各占一张卡片
    assert "feedItems" in page
    for key in ("resume_items", "latest_results", "recent_tasks"):
        assert key in page

    # 空态由「这一块有没有数据」决定：待处理为 0 时不留一块写着「暂无」的空卡片
    assert 'v-if="payload.attention.length"' in attention_bundle
    assert 'v-if="payload.running_items.length"' in attention_bundle

    # 已下线的旧卡片不得回来
    for retired in ("WorkbenchResults", "WorkbenchResume", "WorkbenchTasks", "WorkbenchMobileViewAll"):
        assert retired not in page
    assert "今日运行正常" not in page
    assert "待处理 0" not in page

    # 顶栏刷新按钮的口径保持不变
    assert "workbench-refresh-btn" in page
    assert "hover:bg-primary/5 hover:text-primary" in page
    assert ">刷新<" in page or '"刷新"' in page or "'刷新'" in page

    # 数据源异常要能被看见
    assert "failedSources" in page
    assert "部分数据暂时无法获取" in page

    # 路由动作仍然闭合
    assert "openMyTasks" in page
    assert 'tab: "tasks"' in page
    assert 'view: "history"' in page
    assert "open_task_run" in page
    assert "open_task" in page
    assert "next_scheduled_item" in attention_bundle
    assert "personal_resources" in page
    assert "useBranding" in page


def test_every_backend_resource_key_has_an_icon():
    """后端 PERSONAL_RESOURCE_DEFS 新增一项时，前端图标表必须同步。

    漏配不会报错，只会落到 fallback 的「灰色感叹号」——看图的人会以为这一项出错了，
    比没有图标更糟（`WorkbenchPersonalResources.vue` 的注释也提过同一个坑，但没有测试守住）。
    """
    from app.services.workbench_home_service import PERSONAL_RESOURCE_DEFS

    grid = _read("frontend/src/components/workbench/WorkbenchResourceGrid.vue")
    block = grid[grid.index("const resourcePaths"):grid.index("const fallbackPaths")]
    configured = set(re.findall(r"^  (\w+): \[", block, flags=re.MULTILINE))
    expected = {spec["key"] for spec in PERSONAL_RESOURCE_DEFS}

    assert expected <= configured, f"以下资源 key 还没配图标: {sorted(expected - configured)}"


def test_workbench_route_navigation_and_actions_are_closed():
    router = _read("frontend/src/router/index.ts")
    dashboard = _read("frontend/src/views/Dashboard.vue")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    login = _read("frontend/src/views/Login.vue")

    from app.services.menu_seed import BUILTIN_BY_CODE

    assert "path: 'workbench'" in router
    assert "name: 'PersonalWorkbench'" in router
    # 侧栏入口已入库：文案与「无权限码、人人可见」都由菜单数据决定，不再写死在 Dashboard
    workbench = BUILTIN_BY_CODE["menu:workbench"]
    assert workbench.label == "我的工作台"
    assert workbench.permission_code is None
    assert "SidebarMenuLink" in dashboard
    assert 'if (route.name === "PersonalWorkbench") return "p-0 sm:px-4 sm:pt-2.5 sm:pb-4 md:px-6 md:pt-3 md:pb-6 lg:px-8 lg:pt-3.5 lg:pb-6"' in dashboard
    # 落地页可在「菜单管理」里配置，因此 homeRoute 先取 landingPath，未配置时才退回角色口径
    assert (
        "landingPath.value || (userInfo.value.role === 'admin' ? '/dashboard' : '/dashboard/workbench')"
        in dashboard
    )
    assert ':to="homeRoute"' in dashboard
    assert "router.push('/dashboard/workbench')" in login
    for action in (
        "open_task_log",
        "open_task",
        "open_digest",
        "open_report",
        "open_conversation",
        "open_agent",
        "open_scenario",
    ):
        assert action in page
    assert 'dataset_portal: "1"' in page


def test_workbench_components_emit_actions_and_drop_decorative_noise():
    attention = _read("frontend/src/components/workbench/WorkbenchAttention.vue")
    running = _read("frontend/src/components/workbench/WorkbenchRunning.vue")
    feed = _read("frontend/src/components/workbench/WorkbenchFeed.vue")
    agents = _read("frontend/src/components/workbench/WorkbenchAgents.vue")
    scenarios = _read("frontend/src/components/workbench/WorkbenchScenarios.vue")
    resources = _read("frontend/src/components/workbench/WorkbenchResourceGrid.vue")
    display = _read("frontend/src/utils/workbenchDisplay.ts")

    for component, event in (
        (attention, "open-item"),
        (attention, "view-all"),
        (running, "open-item"),
        (feed, "open-item"),
        (feed, "view-all"),
        (agents, "open-agent"),
        (scenarios, "open-scenario"),
    ):
        assert event in component
    assert "emit('select'" in resources or 'emit("select"' in resources

    # 左侧竖条是「需要你处理」唯一的常驻色彩
    assert "bg-red-500" in attention

    # 活动流按类型筛选：三类活动混排在一条时间线上，靠 tab 回到单一类型
    for value in ('value: "conversation"', 'value: "report"', 'value: "task"'):
        assert value in feed
    assert "resolveWorkbenchKind" in feed

    # 列表没有数据时给下一步，而不是留一块虚线占位
    assert "还没有生成过产出" in feed
    assert "还没有会话" in feed
    assert "当前还没有可用的业务场景" in scenarios

    # 以下都是旧实现里被点出来的具体问题，不允许回退
    assert "animate-pulse" not in running  # 固定 33% 的假进度条
    assert "w-1/3" not in running
    for placeholder in ("更多会话会出现在这里", "更多产出会出现在这里", "更多执行记录会出现在这里"):
        assert placeholder not in feed
    assert "来源：" not in attention
    assert "来源：" not in running
    for emoji in ("⏱", "📰", "📊", "💬", "🔔", "🤖"):
        assert emoji not in display

    assert "formatWorkbenchRelativeTime" in display
    assert "formatWorkbenchDurationMs" in display
    assert "workbenchActionLabel" in display
    assert 'open_task_run' in display
    assert 'scheduled: "活跃"' in display
    assert 'stopped: "已暂停"' in display


def test_workbench_personal_resource_cards_link_to_personal_tabs():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    cards = _read("frontend/src/components/workbench/WorkbenchPersonalResources.vue")
    types = _read("frontend/src/types/workbench.ts")

    assert "WorkbenchResourceGrid" in canvas
    assert "personal_resources" in page
    assert "personal_resources" in types
    assert 'path: "/dashboard/personal"' in page
    assert "query: { tab: item.tab }" in page
    assert "formatTokenCompact" in cards
    for key in ("memory", "tokens", "data", "skills", "mcp", "tasks", "inbox"):
        assert key in _read("app/services/workbench_home_service.py")
    assert "filterWorkbenchPersonalResources" in page
    assert "WORKBENCH_HIDDEN_RESOURCE_KEYS" in _read("frontend/src/constants/personalResources.ts")
    assert "openPortalInboxPanel" in page
    assert "isInboxPersonalResource" in page
    assert "sm:grid-cols-5" in cards or "xl:grid-cols-6" in cards


def test_workbench_personal_resources_emits_select_instead_of_router():
    source = _read("frontend/src/components/workbench/WorkbenchPersonalResources.vue")
    assert 'emit("select"' in source or "emit('select'" in source
    assert 'path: "/dashboard/personal"' not in source
    assert "useRouter" not in source


def test_personal_workbench_wires_resource_select_to_personal_center():
    source = _read("frontend/src/views/PersonalWorkbench.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    assert "WorkbenchResourceGrid" in canvas
    assert "@select=" in canvas
    assert "@open-resource=" in source
    assert 'path: "/dashboard/personal"' in source


def test_task_center_accepts_workbench_task_target():
    source = _read("frontend/src/views/TaskCenter.vue")

    assert "useRoute" in source
    assert "route.query.task_id" in source
    assert "openLogs(target)" in source


def test_chat_host_forwards_workbench_conversation_and_agent_targets():
    chat = _read("frontend/src/views/Chat.vue")
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_routing = _read("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")

    assert "route.query.conversation_id" in chat
    assert "route.query.agent_id" in chat
    assert "watch(" in chat
    assert "sendInitConfig()" in chat
    assert "requestedConversationId" in embed
    assert "data.conversation_id" in embed
    assert "useEmbedRoutingAndAgents(" in embed
    assert "applyIntegrationAgentLock(agentId)" in embed
    assert "switchToExpert" in embed_routing
    assert "if (data.agent_id)" in embed


def test_new_session_clears_workbench_conversation_pin():
    """从工作台带 conversation_id 进入后，新会话不得再被 resume id / URL 钉回旧会话。"""
    chat = _read("frontend/src/views/Chat.vue")
    embed = _read("frontend/src/views/EmbedChat.vue")

    assert "requestedConversationId = \"\"" in embed
    assert "clear_host_conversation_pin" in embed
    assert 'type: "CONVERSATION_CHANGED"' in embed
    assert "clearHostConversationPin" in chat
    assert "clear_host_conversation_pin" in chat
    assert "skipNextQueryInit" in chat
    assert "delete nextQuery.conversation_id" in chat


def test_scenario_browse_routes_allow_chat_users():
    router = _read("frontend/src/router/index.ts")
    assert "path: 'scenario-templates'" in router
    assert "meta: { perm: 'menu:ai_chat', title: '场景模板' }" in router
    assert "meta: { perm: 'menu:ai_chat', title: '模板详情' }" in router
    assert "meta: { perm: 'menu:agent_management', title: '交付向导' }" in router


def test_workbench_agent_cards_prefer_agent_avatar():
    """助手卡片必须优先展示智能体自己的头像，没配置时才回退名称首字。"""
    agents = _read("frontend/src/components/workbench/WorkbenchAgents.vue")
    workbench_type = _read("frontend/src/types/workbench.ts")

    assert "agentOwnAvatarUrl" in agents
    assert 'class="h-full w-full object-cover"' in agents
    assert "{{ initial(agent.name) }}" in agents
    assert "avatar_url?: string" in workbench_type


def test_workbench_layout_state_guards_failed_load_and_stale_responses():
    source = _read("frontend/src/composables/useWorkbenchLayout.ts")

    assert "layoutLoadFailed" in source
    assert "layout_invalid" in source
    assert "invalidatePendingLayoutResponses" in source
    assert "onScopeDispose(() => {" in source
    assert "flushPendingPersist" in source
    assert "hasPendingPersist" in source
    assert "schedulePersistLayout" in source
    assert "rollbackUnsavedLayout" in source
    assert "captureSavedLayout" in source
    assert "AUTOSAVE_DEBOUNCE_MS" in source
    assert "REPORT_METRICS_BATCH_SIZE" in source
    assert "for (let start = 0; start < ids.length; start += REPORT_METRICS_BATCH_SIZE)" in source
    assert "const hadPendingPersist = persistTimer.value !== null" in source
    assert "loadSeq += 1" in source
    assert "if (seq !== loadSeq) return" in source
    assert "layoutFingerprint(" in source
    assert 'return "superseded"' in source
    assert "lastSavedBaselineSeq" in source
    assert "if (loading.value || layoutLoadFailed.value) return" in source


def test_workbench_layout_save_uses_revision_and_serializes_full_layout_writes():
    source = _read("frontend/src/composables/useWorkbenchLayout.ts")
    types = _read("frontend/src/types/workbench.ts")

    assert "revision: number" in types
    assert "revision: 0" in source
    assert "layoutEpoch" in source
    assert "persistChain" in source
    assert 'status === 409' in source
    assert "layoutLoadFailed" in source


def test_workbench_layout_superseded_save_keeps_last_saved_draft_baseline():
    source = _read("frontend/src/composables/useWorkbenchLayout.ts")

    # 保存中切页签导致 fingerprint 判定 superseded 时，服务端其实已经落库；
    # draftSnapshot 必须更新到这次成功保存的基线，不能点取消就把它回滚掉。
    assert "draftSnapshot.value = cloneViews(validData ? data!.views : payloadViews)" in source
    assert "draftActiveViewId.value = validData ? data!.active_view_id : payloadActiveId" in source


def test_workbench_layout_drains_queued_saves_before_edit_and_freezes_queued_payload():
    source = _read("frontend/src/composables/useWorkbenchLayout.ts")

    # 进入编辑前必须等全部防抖/排队/在途保存落完之后再取 draftSnapshot；不能用
    # epoch 直接作废（那样界面有改动但根本没发 PUT，取消编辑/刷新就丢）。
    assert "async function drainPendingPersists" in source
    assert "await drainPendingPersists()" in source
    assert "editEnterPromise" in source
    assert "pendingPersistTasks.value <= 1" in source
    assert "cloneViews(nextViews ?? layout.value.views)" in source
    assert "persistTimer.value !== null || pendingPersistTasks.value > 0" in source
    assert "lastPersistOutcome" in source
    assert "const drained = await drainPendingPersists()" in source
    assert "if (!drained) return" in source
    assert "enteringEdit" in source
    # 409 不能无提示整份 loadLayout 覆盖本地（加载期间的新修改会被静默作废）；
    # 改为暂停保存，交给用户点「重试加载布局」。
    assert "layoutLoadFailed.value = true" in source
    assert "params: { revision: layout.value.revision }" in source


def test_workbench_enter_edit_keeps_previous_save_failure_message():
    source = _read("frontend/src/composables/useWorkbenchLayout.ts")
    start = source.index("const enterEditMode")
    end = source.index("const cancelEditMode", start)
    enter_block = source[start:end]

    # 保存失败后用户再点「自定义工作台」时不能再把失败提示清掉；
    # 是否允许继续编辑（已加载到回滚后的基线）不是数据丢失，提示必须还在。
    assert 'error.value = ""' not in enter_block
    assert "if (!drained) return" in enter_block


def test_workbench_destructive_actions_do_not_default_to_confirm():
    modal = _read("frontend/src/components/ConfirmModal.vue")
    page = _read("frontend/src/views/PersonalWorkbench.vue")

    assert "initialFocus?: 'confirm' | 'cancel'" in modal
    assert 'initial-focus="cancel"' in page
    assert "deleteConfirmOpen" in page
    assert '@confirm="confirmDeleteActiveView"' in page
    assert "requestDeleteActiveView" in page
    assert 'deleteActiveView"' not in page


def test_workbench_page_survives_home_failure_and_guards_unsaved_leave():
    page = _read("frontend/src/views/PersonalWorkbench.vue")

    assert "canvasPayload" in page
    assert ':payload="canvasPayload"' in page
    assert 'v-else-if="payload"' not in page
    assert "layoutLoadFailed" in page
    assert "重试加载布局" in page
    assert ':disabled="layoutLoadFailed || layoutLoading || enteringEdit"' in page
    assert "onBeforeRouteLeave" in page
    assert 'addEventListener("beforeunload"' in page
    assert "loadLayout()" in page


def test_workbench_canvas_height_flex_and_resize_guards():
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    markdown = _read("frontend/src/components/workbench/WorkbenchMarkdownNoteWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")
    inbox = _read("frontend/src/components/workbench/WorkbenchInboxWidget.vue")
    kb_search = _read("frontend/src/components/workbench/WorkbenchKbSearchWidget.vue")
    memory = _read("frontend/src/components/workbench/WorkbenchMemoryPinWidget.vue")
    report_chart = _read("frontend/src/components/workbench/WorkbenchReportChartWidget.vue")

    # 手动高度 = 卡片外框高度：外框负责行轨对齐，主体只负责吃掉编辑器 chrome 后的剩余高度。
    assert "'min-h-0 flex-1'" in canvas
    assert "min-h-0 shrink-0" not in canvas
    assert "const resizeMoved = ref(false)" in canvas
    assert "resizeMoved.value && resizingId.value === widget.id" in canvas
    assert "event.button !== 0" in canvas
    assert "setPointerCapture" in canvas
    assert 'window.addEventListener("blur", onResizeWindowBlur)' in canvas
    assert "event.currentTarget.contains(nextTarget)" in canvas
    assert "if (resizingId.value) return" in canvas
    assert "function onResizePointerUp(event: PointerEvent)" in canvas
    for source in (notes, markdown, focus, inbox, kb_search, memory, report_chart):
        assert ":class=\"widget.height_px ? 'min-h-0 flex-1' : 'max-h-" in source


def test_workbench_height_resize_uses_row_tracks_and_alignment_guides():
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")

    # 高度改走 36px 行轨（20px 行 + 16px gap），不再是 12px 的随手步进。
    assert "@/utils/workbenchHeightTrack" in canvas
    assert "snapWorkbenchHeightToTrack(" in canvas
    assert "workbenchTrackBoundaries(" in canvas
    assert "computeWorkbenchHeightGuide(" in canvas
    assert "let resizeStartRows = 0" in canvas
    assert "snapHeightToGrid" not in canvas
    assert "resizeChromeExtra" not in canvas
    assert "snapWorkbenchHeightToTrack(heightPx)" in layout

    # 手动高度挂在卡片外框（.wcard）上，body 只用 flex-1 填满 chrome 之后的剩余区域；
    # 这样编辑态 30px 顶栏 + 18px 底把手消失后，外框 height_px 和底边行轨都不变。
    assert ":style=\"[cardGridStyle(widget), cardHeightStyle(widget)]\"" in canvas
    assert "function cardHeightStyle" in canvas

    # 拖拽时三层反馈：全宽行轨线、底边对齐线（含对齐对象）、16px 间距标尺。
    assert 'data-testid="workbench-height-guides"' in canvas
    assert 'data-testid="workbench-height-guide-align"' in canvas
    assert 'data-testid="workbench-height-gap-ruler"' in canvas
    assert 'data-testid="workbench-height-resize-bubble"' in canvas
    assert "heightGuides.alignedIds.includes(widget.id)" in canvas
    assert "heightGuides.alignedLabel" in canvas
    assert "heightGuides.gapPx" in canvas
    assert "scheduleHeightGuideUpdate" in canvas
    # 跨过 768px 断点或窗口宽度变化时，参考线要跟着清掉/重算，不能留在旧 12 栏坐标上。
    assert "watch(isDesktop" in canvas
    assert "if (resizingId.value) scheduleHeightGuideUpdate()" in canvas

    # 把手可聚焦、可用 ↑ ↓ 逐行轨调高（与原型里的键盘操作一致）。
    assert ':aria-valuenow="widgetTrackRowsForDisplay(widget)"' in canvas
    assert ':aria-valuetext="widgetHeightAriaText(widget)"' in canvas
    assert '@keydown="onHeightResizeKeydown($event, widget)"' in canvas
    assert "keyboardHeightTimer" in canvas


def test_workbench_card_span_selector_is_a_compact_dropdown():
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")

    # 编辑条窄卡上五个 inline 宽度按钮 + 高度按钮会把工具挤到第二行；宽度改成下拉。
    assert "<select" in canvas
    assert ":value=\"widget.span\"" in canvas
    assert '@change="onSpanSelectChange($event, widget.id)"' in canvas
    assert "$emit('resize', widget.id, opt.span)" not in canvas
    assert "function onSpanSelectChange" in canvas
    assert "WORKBENCH_SPAN_OPTIONS" in canvas


def test_workbench_auto_height_cards_are_track_aligned_by_body_padding():
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")

    # 自动高度卡片用“正文底部 padding 补齐到 36n-16”，而不是把 height_px 写成固定高度；
    # 内容变长/变窄时仍能通过 ResizeObserver 重新测量、增删余量。
    assert "workbenchAutoTrackRows(targetTotalH)" in canvas
    assert "workbenchAutoTrackPadding" in canvas
    assert "function autoHeightBodyStyle" in canvas
    assert ':style="autoHeightBodyStyle(widget)"' in canvas
    assert "stripAutoTrackPadding" in canvas


def test_workbench_feed_header_is_inside_the_card():
    feed = _read("frontend/src/components/workbench/WorkbenchFeed.vue")

    card_start = feed.index('<div class="overflow-hidden rounded-xl border border-gray-200/80')
    header_start = feed.index("<WorkbenchSectionHeader :title=\"title || '最近活动'\">")
    filter_start = feed.index('v-for="option in filterOptions"')
    assert card_start < header_start < filter_start
    assert feed[:card_start].count("WorkbenchSectionHeader") == 0


def test_workbench_attention_and_running_headers_are_inside_cards():
    for name in ("WorkbenchAttention.vue", "WorkbenchRunning.vue"):
        source = _read(f"frontend/src/components/workbench/{name}")
        card_start = source.index('<div class="overflow-hidden rounded-xl')
        header_start = source.index("<WorkbenchSectionHeader")
        assert card_start < header_start, name


def test_workbench_attention_empty_state_is_a_filled_card():
    source = _read("frontend/src/components/workbench/WorkbenchAttentionBundle.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")

    # 全部为空时不再只剩一行细条：给一张有标题、图标、说明与入口的空态卡片，并撑出可用高度。
    assert "isEmptyState" in source
    assert "min-h-[200px]" in source
    assert "今天没有待处理事项" in source
    assert "需要你确认的事项、正在运行的任务和即将执行的定时任务" in source
    assert "查看全部任务 →" in source
    assert "title?: string" in source
    assert ":title=\"widget.title || '待处理与运行态'\"" in canvas
    # 空态卡片的标题行也要有和普通组件一致的 24px SVG 图标。
    assert "M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" in source
    assert "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400" in source


def test_workbench_height_resize_supports_numeric_input_and_auto_scroll():
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")

    # 高度数值可输入（留空回自动），同时保留旧的“一键恢复自动高度”按钮。
    assert 'type="number"' in canvas
    assert '@change="onHeightInputChange($event, widget)"' in canvas
    assert "function onHeightInputChange" in canvas
    assert "高 {{ effectiveWidgetHeight(widget) }}px ×" not in canvas

    # 长画布拖高：靠近视口上下边缘时按容器滚动，滚动量补进拖拽 delta。
    assert "workbenchDragScrollSpeed" in canvas
    assert "findWorkbenchScrollContainer" in canvas
    assert "requestAnimationFrame" in canvas
    assert "resizeScrollFrame" in canvas
    assert "resizeScrollOffset" in canvas


def test_workbench_config_drawer_guards_stale_async_submit_and_url_traversal():
    drawer = _read("frontend/src/components/workbench/WorkbenchWidgetConfigDrawer.vue")
    embed = _read("frontend/src/components/workbench/WorkbenchEmbedWebWidget.vue")

    assert "const stillCurrent =" in drawer
    assert "requestSeq === submitSeq" in drawer
    assert "sharesLoadPromise" in drawer
    assert "sharesLoadSeq" in drawer
    assert "reportsLoadSeq" in drawer
    assert "reportsLoadFailed" in drawer
    assert "sharesLoadFailed" in drawer
    assert "if (!targetDraft.config.share_id)" in drawer
    assert "hasUnsafeUrlPath" in drawer
    assert 'targetDraft.config.share_name = ""' in drawer
    assert "event.target.checked = true" in drawer
    assert "hasUnsafeUrlPath" in embed
    assert "isInternalShareUrl" in embed


def test_workbench_new_view_modal_ignores_ime_enter_and_keeps_unique_name_bounded():
    modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")

    assert "event.isComposing" in modal
    assert "handleNameEnter" in modal
    assert "appendSuffixWithinLimit" in modal
    assert "const clean = (base.trim() || \"自定义视图\").slice(0, 32)" in modal


def test_workbench_my_templates_has_backend_table_and_api_contract():
    mysql = _read("db-prod/V247-add-workbench-templates.sql")
    pg = _read("db-prod-pg/V145-add-workbench-templates.sql")
    for sql in (mysql, pg):
        assert "portal_workbench_templates" in sql
        assert "user_id" in sql
        assert "template_json" in sql
        assert "schema_version" in sql
        assert "ux_portal_workbench_templates_user_name" in sql
        assert "idx_portal_workbench_templates_user_updated" in sql
    assert "VARCHAR(32)" in mysql and "VARCHAR(32)" in pg
    assert "JSON" in mysql and "JSONB" in pg

    model = _read("app/models/workbench_layout.py")
    assert 'class PortalWorkbenchTemplate' in model
    assert '__tablename__ = "portal_workbench_templates"' in model
    assert 'Index("ux_portal_workbench_templates_user_name", "user_id", "name", unique=True)' in model

    service = _read("app/services/workbench_template_service.py")
    assert "class WorkbenchTemplateService" in service
    assert "normalize_and_validate_layout" in service
    assert "portal_workbench_templates" in service
    # 单用户模板上限 + 列表查询 LIMIT 兜底，防止恶意大 JSON 撑爆 DB 与列表 OOM
    assert "MAX_TEMPLATES_PER_USER" in service
    assert ".limit(MAX_TEMPLATES_PER_USER)" in service

    endpoint = _read("app/api/portal/endpoints/workbench.py")
    assert '"/templates"' in endpoint
    assert '"/templates/{template_id}"' in endpoint
    assert "WorkbenchTemplateService.list_templates" in endpoint
    assert "WorkbenchTemplateService.create_template" in endpoint
    assert "WorkbenchTemplateService.delete_template" in endpoint


def test_workbench_my_templates_frontend_wiring_contract():
    composable = _read("frontend/src/composables/useWorkbenchTemplates.ts")
    assert '"/api/portal/workbench/templates"' in composable
    assert "axios.get" in composable and "axios.post" in composable and "axios.delete" in composable
    assert "loadTemplates" in composable and "saveTemplate" in composable and "deleteTemplate" in composable
    assert "storage_ready" in composable

    page = _read("frontend/src/views/PersonalWorkbench.vue")
    assert "useWorkbenchTemplates" in page
    assert 'data-testid="workbench-save-template-button"' in page
    assert 'data-testid="workbench-save-template-dialog"' in page
    assert "存为我的模板" in page
    assert "handleSaveAsMyTemplate" in page
    assert "handleDeleteMyTemplate" in page
    assert "myWorkbenchTemplates" in page
    assert "myTemplatesLoading" in page
    assert "myTemplatesError" in page
    assert "@delete-template" in page
    assert "loadMyWorkbenchTemplates" in page
    assert "createView(payload.name, payload.preset || \"mixed\", payload.widgets)" in page

    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    assert "widgetsOverride?: WorkbenchWidget[]" in layout
    assert "widgetsOverride !== undefined" in layout
    assert 'preset: widgetsOverride !== undefined ? "custom" : preset' in layout

    modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")
    assert "我的模板" in modal
    assert "templateSource" in modal
    assert "selectedMyTemplateId" in modal
    assert "selectMyTemplate" in modal
    assert 'e: "delete-template"' in modal
    assert "widgets?: WorkbenchWidget[]" in modal
    assert "myTemplatesLoading" in modal
    assert "myTemplatesError" in modal
    assert "data-testid=\"template-source-mine\"" in modal

    types = _read("frontend/src/types/workbench.ts")
    assert "export interface WorkbenchTemplate" in types
    assert "widgets: WorkbenchWidget[]" in types


def test_workbench_edit_history_and_unsaved_shortcut_contract():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    assert "interface WorkbenchEditSnapshot" in layout
    assert "const MAX_EDIT_HISTORY = 30" in layout
    assert "undoStack = ref<WorkbenchEditSnapshot[]>([])" in layout
    assert "const undo = ()" not in layout  # 实际是 function undo 声明
    assert "function undo()" in layout and "function redo()" in layout
    assert "function editUndoably(" in layout
    assert "undoStack.value.push(before)" in layout
    assert "redoStack.value = []" in layout
    assert "editUndoably(() => updateActiveWidgets((list) => [...list, widget]))" in layout
    assert "editUndoably(() => updateActiveWidgets((list) => list.filter" in layout

    page = _read("frontend/src/views/PersonalWorkbench.vue")
    assert 'data-testid="workbench-undo-button"' in page
    assert 'data-testid="workbench-redo-button"' in page
    assert 'data-testid="workbench-draft-chip"' in page
    assert "handleWorkbenchKeydown" in page
    assert "event.metaKey" in page and "event.ctrlKey" in page
    assert "event.shiftKey" in page
    assert "handleUndo" in page and "handleRedo" in page


def test_workbench_template_confirm_and_copy_contract():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    modal = _read("frontend/src/components/workbench/WorkbenchPresetConfirmModal.vue")

    assert "WorkbenchPresetConfirmModal" in page
    assert "presetConfirmKey" in page
    assert "handleReplaceWithPreset" in page
    assert "handleCreateNewViewFromPreset" in page
    assert "data-testid=\"workbench-preset-confirm-modal\"" in modal
    assert "替换当前视图" in modal
    assert "新建为视图" in modal
    assert "撤销" in modal
    assert "buildPresetWidgets" in modal

    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    assert '(e: "duplicate", widgetId: string): void' in canvas
    assert "复制卡片（配置一起复制）" in canvas
    assert '@click="$emit(\'duplicate\', widget.id)"' in canvas
    assert '@duplicate="duplicateWidget"' in page
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    assert "const duplicateWidget = (widgetId: string)" in layout
    assert "const duplicateView = (viewId: string)" in layout
    assert "copiedWidgets(source.widgets)" in layout


def test_workbench_local_draft_recovery_contract():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    assert "workbenchDraftStorageKey" in layout
    assert "localStorage.setItem(key, JSON.stringify(payload))" in layout
    assert "readLocalDraft()" in layout
    assert "const hasRecoverableDraft = computed(() => Boolean(localDraft.value))" in layout
    assert "localDraftStale" in layout
    assert "const restoreLocalDraft = async" in layout
    assert "flushLocalDraft" in layout and "discardLocalDraft" in layout
    assert "data-testid=\"workbench-draft-banner\"" in page
    assert "handleRestoreLocalDraft" in page
    assert "handleDiscardLocalDraft" in page
    assert "flushLocalDraft()" in page
    assert "当前修改已自动暂存为本机草稿" in page


def test_workbench_view_manager_and_backup_contract():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    manager = _read("frontend/src/components/workbench/WorkbenchViewManagerModal.vue")
    reset = _read("frontend/src/components/workbench/WorkbenchResetBackupModal.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")

    assert 'data-testid="workbench-view-manager-button"' in page
    assert "WorkbenchViewManagerModal" in page
    assert "data-testid=\"workbench-view-manager-modal\"" in manager
    assert "上移" in manager and "下移" in manager and "设为默认" in manager and "复制" in manager and "删除" in manager
    assert "openViewManager" in page
    assert "handleViewManagerDuplicate" in page
    assert "handleViewManagerRemove" in page
    assert "setDefaultView" in page and "moveViewOrder" in page
    assert "default_view_id" in layout

    assert "WorkbenchResetBackupModal" in page
    assert "data-testid=\"workbench-reset-backup-modal\"" in reset
    assert "仅重置当前视图" in reset
    assert "重置全部工作台" in reset
    assert "导出布局 JSON" in reset and "导入布局 JSON" in reset
    assert "openResetBackupModal" in page
    assert "handleResetCurrentView" in page and "handleResetAllViews" in page
    assert "handleExportLayout" in page and "handleImportLayoutFile" in page
    assert "const resetActiveViewToDefault" in layout
    assert "const resetAllViewsToDefault" in layout
    assert "const importLayoutDraft" in layout

    mysql = _read("db-prod/V248-add-workbench-default-view.sql")
    pg = _read("db-prod-pg/V146-add-workbench-default-view.sql")
    assert "default_view_id" in mysql and "default_view_id" in pg
    model = _read("app/models/workbench_layout.py")
    assert 'default_view_id = Column(String(64), nullable=True' in model


def test_workbench_review_regression_guards_contract():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    manager = _read("frontend/src/components/workbench/WorkbenchViewManagerModal.vue")
    validator = _read("frontend/src/utils/workbenchLayoutRestore.ts")
    cleanup = _read("frontend/src/utils/sessionCleanup.ts")

    # 有未处理草稿时不能绕过 banner 的「恢复 / 丢弃」选择，也不能悄悄进编辑。
    assert '@click="handleEnterEditMode"' in page
    assert "if (hasRecoverableDraft.value)" in page
    assert "function openViewManager()" in page
    assert "if (editing.value) viewManagerOpen.value = true" in page
    assert "v-if=\"activeTab === 'workbench' && editing\"" in page

    # 草稿与 JSON 导入共用结构校验；草稿 key 不再落到 anonymous，并纳入登出清理。
    assert "validateWorkbenchViewsForRestore" in layout and "validateWorkbenchViewsForRestore" in page
    assert '"/api/portal/workbench/layout/validate"' in page
    assert "resolveWorkbenchDraftWriteTarget(draftOwnerId, currentUserId.value)" in layout
    assert "workbenchDraftStorageKey(ownerId)" in layout
    assert "nanzi:workbench-edit-draft:v1:" in cleanup
    assert "if (viewIds.has(view.id)) return" in validator
    assert "if (widgetIds.has(widget.id)) return" in validator
    assert "ALLOWED_WIDGET_TYPES" in validator

    # 模板新建视图必须重新分配 widget id，避免跨视图 key 复用。
    assert "copiedWidgets(widgetsOverride)" in layout
    # 编辑态视图切换进撤销历史，避免旧快照的 active 被 undo 带回来。
    assert "if (editing.value) {" in layout
    assert "editUndoably(() => {" in layout
    assert "active_view_id: viewId" in layout
    # 新输入框的 IME 回车守卫。
    assert "onSaveTemplateEnter" in page
    assert "event.isComposing || event.keyCode === 229" in page
    assert "event.isComposing || event.keyCode === 229" in manager
    # 草稿 revision 也触发保存，superseded 响应后才不会把草稿版本判旧。
    assert "layout.value.revision,\n    ]," in layout


def test_workbench_leave_confirm_uses_custom_modal_not_native_confirm():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    modal = _read("frontend/src/components/ConfirmModal.vue")

    assert "window.confirm" not in page
    assert "function askWorkbenchConfirm(" in page
    assert "function resolveWorkbenchConfirm(" in page
    assert 'v-if="workbenchConfirm"' in page
    assert '@confirm="resolveWorkbenchConfirm(true)"' in page
    assert '@cancel="resolveWorkbenchConfirm(false)"' in page
    assert 'confirmText: "离开编辑"' in page
    assert 'cancelText: "继续编辑"' in page
    assert "当前修改已自动暂存为本机草稿" in page
    assert "workbenchConfirm.value" in page
    # 只有真正关闭/刷新页面时的 beforeunload 仍保留浏览器原生提示（不可定制）。
    assert "handleBeforeUnload" in page
    assert "initialFocus?: 'confirm' | 'cancel'" in modal


def test_workbench_review_round2_guard_contract():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    templates = _read("frontend/src/composables/useWorkbenchTemplates.ts")
    cleanup = _read("frontend/src/utils/sessionCleanup.ts")

    # 草稿写失败必须如实告知；离开确认文案按 flush 结果分支。
    assert "const localDraftSaveFailed = ref(false)" in layout
    assert "function flushLocalDraft(): boolean" in layout
    assert "const draftSaved = flushLocalDraft()" in page
    assert "最新修改未能暂存" in page
    assert 'data-testid="workbench-draft-save-failed-chip"' in page

    # 登出/401 时同步失效同文档的 useUser 内存快照，且无身份时不让守卫把人留在失效会话。
    assert "nanzi:user-info-updated" in cleanup and "dispatchEvent" in cleanup
    assert "if (!userInfo.value) return true" in page
    assert "const { userInfo } = useUser()" in page

    # 恢复草稿期间丢弃/重复点击的竞态：认领草稿 + busy 禁用。
    assert "const restoringDraft = ref(false)" in layout
    assert "if (!storedDraft || restoringDraft.value) return false" in layout
    assert "localDraft.value !== storedDraft" in layout
    assert ":disabled=\"restoringDraft\"" in page

    # 工具栏窄时左侧可滚，右侧主操作固定可见；可聚焦滚动区有语义。
    assert "flex min-w-0 flex-1 flex-nowrap items-center gap-2 overflow-x-auto" in page
    assert 'role="region"' in page and 'aria-label="视图名称与模板工具，可左右滚动"' in page
    assert "tabindex=\"0\"" in page

    # 模板列表的旧 GET 回包不再能覆盖刚保存/删除的列表；新的 view id 防同毫秒碰撞。
    assert "loadSeq += 1" in templates
    assert "loading.value = false" in templates
    assert "function nextViewId()" in layout

    # 导入先用服务端 normalize 再 apply；ConfirmModal 换文案时重挂载保持焦点正确。
    assert '"/api/portal/workbench/layout/validate"' in page
    assert "workbenchConfirmSeq" in page and ':key="workbenchConfirmSeq"' in page
    # 视图名输入 IME 期间不写 state。
    assert "handleActiveViewNameInput" in page
    assert "if ((event as InputEvent).isComposing) return" in page


def test_save_layout_does_not_wait_for_report_metrics_before_finishing():
    """PUT 成功后的「已保存」收尾不能跨过一个网络 await 再清草稿。"""
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    start = layout.index("async function persistLayoutNow(")
    end = layout.index("function persistLayout(", start)
    persist_body = layout[start:end]

    assert 'return "saved"' in persist_body
    assert "await loadReportMetrics()" not in persist_body
    assert "void loadReportMetrics()" in persist_body


def test_workbench_focus_configuration_reads_the_target_widget_state():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")

    assert "useWorkbenchPersonalState()" not in page
    assert "getWorkbenchPersonalState(widget.id)" in page
    assert "getWorkbenchPersonalState(nextWidget.id)" in page
    assert "focusDurationBaseline" in page
    assert "minutes !== focusDurationBaseline.value" in page
    assert "if (!widgetState.loaded) await widgetState.load()" in page
    assert "await widgetState.setFocusDuration(minutes)" in page
    assert "void widgetState.setFocusDuration(minutes)" not in page
    assert "pendingFocusDurations.set(nextWidget.id, minutes)" in page
    assert "await flushPendingFocusDurations()" in page
    # 旧展示配置不再落回 widget.config；新的时长只写对应 widget 的账号状态。
    assert "nextWidget.type === \"focus_countdown\" || nextWidget.type === \"notes\"" in page
    assert "personal: WorkbenchPersonalState" not in canvas
    assert ':personal="personal"' not in canvas


def test_workbench_batch_d_security_race_and_modal_boundaries_contract():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    restore = _read("frontend/src/utils/workbenchLayoutRestore.ts")
    fav_links = _read("frontend/src/utils/workbenchFavoriteLinks.ts")
    new_modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")
    manager = _read("frontend/src/components/workbench/WorkbenchViewManagerModal.vue")
    preset_modal = _read("frontend/src/components/workbench/WorkbenchPresetConfirmModal.vue")
    ws_recent = _read("frontend/src/components/workbench/WorkbenchWorkspaceRecentWidget.vue")
    drawer = _read("frontend/src/components/workbench/WorkbenchWidgetConfigDrawer.vue")

    # 快捷链接安全协议校验贯穿导航入口、收藏合并、草稿/导入恢复与抽屉配置
    assert "export function isSafeWorkbenchQuickLinkUrl(" in fav_links
    assert "isSafeWorkbenchQuickLinkUrl(" in page
    assert "isSafeWorkbenchQuickLinkUrl(" in restore
    assert "isSafeWorkbenchQuickLinkUrl(" in drawer

    # useWorkbenchLayout 卸载守卫、userId 水合草稿补读、rollbackUnsavedLayout 统一指纹
    assert "if (userInfo.value && !layoutLoadFailed.value)" in layout
    assert "if (!prev && next && !editing.value)" in layout
    assert "flushLocalDraftForIdentitySwitch" in layout
    assert "invalidateForIdentityChange" in layout
    assert "const current = layoutFingerprint(" in layout
    assert "const sent = layoutFingerprint(" in layout

    # 弹窗按钮禁用与上限保护
    assert 'const canConfirm = computed(' in new_modal
    assert ':disabled="!canConfirm"' in new_modal
    assert "请先选择一个可用的我的模板" in new_modal
    assert "canCreateView?: boolean" in manager and "maxViewsReason" in manager
    assert "canCreateView?: boolean" in preset_modal and "maxViewsReason" in preset_modal
    assert ':can-create-view="canCreateView"' in page
    assert "if (views.value.length >= WORKBENCH_MAX_VIEWS)" in page

    # 工作空间最近更新防并发覆盖 & 配置抽屉重开允许刷新团队空间列表
    assert "let loadSeq = 0" in ws_recent and "if (seq !== loadSeq) return" in ws_recent
    assert "wsTeamSpacesLoadSeq" in drawer
    assert "if (wsTeamSpaces.value.length) return" not in drawer


def test_workbench_round2_review_restore_and_draft_cleanup_contract():
    restore = _read("frontend/src/utils/workbenchLayoutRestore.ts")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")

    # widgetIds 必须在视图循环之外，拦截跨视图重复 ID，并对个人卡片校验 ID 正则
    assert restore.index("const widgetIds = new Set<string>()") < restore.index("for (let viewIndex = 0;")
    assert "const PERSONAL_WIDGET_ID_RE = /^[A-Za-z0-9_-]{1,64}$/" in restore
    assert '!PERSONAL_WIDGET_ID_RE.test(widget.id)' in restore

    # 导入、套用预设、重置当前视图、重置全部视图、删除视图后必须同步 pendingFocusDurations
    for fn_name in (
        "function handleReplaceWithPreset()",
        "function handleResetCurrentView()",
        "function handleResetAllViews()",
        "async function handleImportLayoutFile(",
        "function confirmDeleteActiveView()",
    ):
        start = page.index(fn_name)
        block = page[start : start + 1400]
        assert "syncPendingFocusDurationsFromViews()" in block, f"{fn_name} 缺少待落盘专注时长同步"

    # 存为我的模板与导出 JSON 统一调用 stripPersonalDraftConfig，saveEditMode 成功前兜底剥离
    assert "export function stripPersonalDraftConfig(" in layout
    save_tpl_start = page.index("async function handleSaveAsMyTemplate()")
    assert "stripPersonalDraftConfig(" in page[save_tpl_start : save_tpl_start + 700]
    save_edit_start = layout.index("const saveEditMode = async")
    save_edit_block = layout[save_edit_start : save_edit_start + 600]
    assert "stripPersonalDraftConfig(layout.value.views)" in save_edit_block


def test_workbench_layout_invalidates_disposed_and_identity_changed_responses():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")

    scope_start = layout.index("onScopeDispose(() => {")
    scope_block = layout[scope_start : scope_start + 900]
    assert "scopeDisposed = true" in scope_block
    assert "loadSeq += 1" in scope_block
    assert "persistSeq += 1" in scope_block

    load_start = layout.index("const loadLayout = async () => {")
    load_block = layout[load_start : load_start + 1800]
    assert "scopeDisposed || lifecycleAbandoned" in load_block
    assert "requestIdentity" in load_block

    save_start = layout.index("async function persistLayoutNow(")
    save_block = layout[save_start : save_start + 2400]
    assert "if (lifecycleAbandoned) return \"superseded\"" in save_block
    assert "if (!hasCurrentLayoutIdentity())" in save_block
    assert "identityMismatchMessage()" in save_block

    invalidate_start = layout.index("function invalidateForIdentityChange()")
    invalidate_block = layout[invalidate_start : invalidate_start + 800]
    assert "loadSeq += 1" in invalidate_block
    assert "persistSeq += 1" in invalidate_block
    assert "layoutEpoch += 1" in invalidate_block


def test_workbench_conflict_rolls_back_non_editing_optimistic_layout():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")

    conflict_start = layout.index("if (err?.response?.status === 409)")
    conflict_block = layout[conflict_start : conflict_start + 1100]
    assert "rollbackUnsavedLayout(payloadViews, payloadActiveId, payloadDefaultViewId ?? null" in conflict_block
    assert "force: true" in conflict_block
