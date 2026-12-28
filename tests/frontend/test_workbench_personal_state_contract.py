from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_personal_state_composable_uses_dedicated_redis_endpoints():
    source = _read("frontend/src/composables/useWorkbenchPersonalState.ts")
    assert "/api/portal/workbench/personal-state" in source
    assert "/api/portal/workbench/personal-state/actions" in source
    for kind in (
        "add_todo",
        "toggle_todo",
        "delete_todo",
        "add_milestone",
        "delete_milestone",
        "focus_start",
        "focus_pause",
        "focus_reset",
        "focus_set_duration",
    ):
        assert f'kind: "{kind}"' in source
    assert "serverOffsetMs" in source
    assert "actionQueue" in source


def test_notes_and_focus_widgets_use_their_own_widget_state_not_widget_config():
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    page = _read("frontend/src/views/PersonalWorkbench.vue")

    assert "useWorkbenchPersonalState" in notes
    assert "useWorkbenchPersonalState(props.widget.id)" in notes
    assert "props.widget.config?.items" not in notes
    assert '@update-widget' not in notes
    assert "personal.addTodo(" in notes
    assert "personal.toggleTodo(" in notes
    assert "personal.deleteTodo(" in notes

    assert "useWorkbenchPersonalState" in focus
    assert "useWorkbenchPersonalState(props.widget.id)" in focus
    assert "props.widget.config?.milestones" not in focus
    assert '@update-widget' not in focus
    assert "focus.value.ends_at" in focus
    assert "personal.startFocus()" in focus
    assert "personal.pauseFocus()" in focus
    assert "personal.resetFocus()" in focus
    assert "personal.addMilestone(" in focus
    assert "personal.deleteMilestone(" in focus

    assert "WorkbenchPersonalState" not in canvas
    assert "personal: WorkbenchPersonalState" not in canvas
    assert ':personal="personal"' not in canvas
    assert "useWorkbenchPersonalState()" not in page
    assert "getWorkbenchPersonalState" in page
    assert "personal.load()" not in page


def test_personal_state_is_cached_per_widget_and_requests_carry_widget_id():
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")

    assert "const personalStates = new Map<string, WorkbenchPersonalState>()" in state
    assert "export function getWorkbenchPersonalState(" in state
    assert "personalStateCacheKey(widgetId)" in state
    assert "useUser().userInfo.value" in state
    assert "return `${userId}:${widgetId}`" in state
    assert "personalStates.get(key)" in state
    assert "personalStates.set(key, state)" in state
    assert "params: { widget_id: widgetId }" in state
    assert "widget_id: widgetId" in state


def test_templates_no_longer_seed_fake_todos_and_milestones():
    catalog = _read("frontend/src/constants/workbenchCatalog.ts")
    assert "点击右上角「自定义工作台」可拖拽调整卡片大小与顺序" not in catalog
    assert "阶段评审节点" not in catalog
    assert "items: []," in catalog
    assert "milestones: []," in catalog


def test_personal_state_requires_a_successful_load_before_rendering_or_writing():
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")

    assert "loaded: boolean" in state
    assert "state.loaded = true" in state
    assert "personal.loaded" in notes
    assert "personal.loaded" in focus
    assert "personal.pending || personal.loading" in notes
    assert "personal.pending || personal.loading" in focus
    # 加载失败的错误不能只和默认空态/25:00 并排显示却仍开放写操作。
    assert "个人数据暂时不可用" in notes
    assert "个人数据暂时不可用" in focus


def test_personal_state_refreshes_on_visibility_and_serializes_load_with_actions():
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")

    assert 'addEventListener("visibilitychange"' in state
    assert 'addEventListener("focus"' in state
    assert "removeEventListener" in state
    assert "onBeforeUnmount" in state
    assert "await actionQueue" in state
    assert "actionEpoch" in state
    assert "pendingAddIds" in state
    assert "crypto.randomUUID" in state


def test_focus_config_only_writes_when_duration_changes():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")

    assert "getWorkbenchPersonalState(widget.id)" in page
    assert "getWorkbenchPersonalState(nextWidget.id)" in page
    assert "focusDurationBaseline" in page
    assert "minutes !== focusDurationBaseline.value" in page
    assert "minutes !== widgetState.focus.duration_minutes" not in page
    assert "if (!widgetState.loaded) await widgetState.load()" in page
    assert "await widgetState.setFocusDuration(minutes)" in page
    assert "void widgetState.setFocusDuration(minutes)" not in page
    assert "pendingFocusDurations.set(nextWidget.id, minutes)" in page
    assert "await flushPendingFocusDurations()" in page
    assert '@click="handleCancelEditMode"' in page
    assert "pendingFocusDurations.clear()" in page
    assert "let configSaveSeq = 0" in page
    assert "saveSeq !== configSaveSeq" in page
    assert "工作台个人数据正在刷新，请稍后再试" not in state
    assert "personal.loaded" not in page
    assert "personal.focus.duration_minutes" not in page


def test_personal_error_is_scoped_to_the_card_that_triggered_it():
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")

    assert "errorArea" in state
    assert "personal.errorArea" in notes
    assert "personal.errorArea" in focus


def test_cross_tab_account_change_reloads_workbench_state():
    page = _read("frontend/src/views/PersonalWorkbench.vue")

    assert "workbenchIdentity" in page
    assert "let establishedIdentity: string | null = workbenchIdentity.value" in page
    assert "if (identity === null) return" in page
    assert "if (identity !== establishedIdentity)" in page
    assert "window.location.reload()" in page
    # 跨标签登出不能再被 null 分支静默忽略；安全重建前要清空旧态、作废在途请求，
    # 并跳过直接导致身份切换的 beforeunload 提示。
    assert 'window.addEventListener("storage", handleWorkbenchStorage)' in page
    assert "resolveWorkbenchIdentityAction(" in page
    assert 'window.location.replace("/login")' in page
    assert "clearWorkbenchPersonalStates()" in page
    assert "clearMyWorkbenchTemplates()" in page
    assert "invalidateForIdentityChange()" in page
    assert "workbench-identity-reset-overlay" in page
    assert "if (identityResetPending.value || !userInfo.value) return" in page
    assert "if (identityResetPending.value) return true" in page


def test_personal_state_reloads_on_topbar_refresh_only_with_provider():
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")

    assert "inject(WORKBENCH_REFRESH_TOKEN_KEY, null)" in state
    assert "const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)" in state
    assert "if (refreshToken) {" in state
    assert "watch(refreshToken, () => {" in state
    assert "lastRefreshAt = Date.now()" in state
    # 刷新联动只在共享 composable 实现一次，两个卡片组件不重复订阅。
    assert "WORKBENCH_REFRESH_TOKEN_KEY" not in notes
    assert "WORKBENCH_REFRESH_TOKEN_KEY" not in focus


def test_personal_state_clears_on_logout_handles_404_and_throttles_background_refresh():
    state = _read("frontend/src/composables/useWorkbenchPersonalState.ts")
    session = _read("frontend/src/utils/userSession.ts")
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")

    # 登出清理作废在途 GET/POST 请求并彻底清空内存缓存与已落库 ID 集合
    assert "export function clearWorkbenchPersonalStates(" in state
    assert "export function setPersistedPersonalWidgetIds(" in state
    assert "export function pruneWorkbenchPersonalStates(" in state
    assert "let invalidated = false" in state
    assert "invalidated = true" in state
    assert "if (invalidated) return false" in state
    assert "if (invalidated) return" in state
    assert "personalStates.clear()" in state
    assert "persistedPersonalWidgetIds.clear()" in state
    assert "hasSyncedPersistedWidgetIds = false" in state
    assert "clearWorkbenchPersonalStates()" in session

    # 精准区分编辑态未落库 404 vs 已落库卡片真 404，并支持 409 冲突自动刷新最新快照
    assert "export async function reloadAllWorkbenchPersonalStates(" in state
    assert "err?.response?.status === 404" in state
    assert "hasSyncedPersistedWidgetIds" in state
    assert "!persistedPersonalWidgetIds.has(widgetId)" in state
    assert "state.unpersisted = true" in state
    assert "state.unpersisted = false" in state
    assert "err?.response?.status === 409" in state
    assert "preserveError: true" in state
    assert "setPersistedPersonalWidgetIds(collectPersonalWidgetIds(" in layout
    assert "pruneWorkbenchPersonalStates(alivePersonalIds)" in page
    assert "reloadAllWorkbenchPersonalStates(alivePersonalIds)" in page

    # 自动刷新 3 秒冷却节流，且后台刷新不清空列表也不禁用输入框
    assert "AUTO_REFRESH_COOLDOWN_MS = 3000" in state
    assert "lastRefreshAt" in state
    assert "personal.loading ? [] :" not in notes
    assert "personal.loading ? [] :" not in focus
    assert "personal.pending || (!personal.loaded && personal.loading)" in notes
    assert "personal.pending || (!personal.loaded && personal.loading)" in focus

    # 编辑态专注时长随草稿/撤销栈同步，发 PUT /layout 前剥离，并按保存后位置映射解析服务端改名后的 ID
    assert "_draft_focus_minutes" in page
    assert "stripPersonalDraftConfig" in layout
    assert "capturePendingFocusDurationTargets()" in page
    assert "views.value[entry.viewIndex]?.widgets[entry.widgetIndex]" in page
    assert '"/api/portal/workbench/personal-state/actions"' in page
    assert 'kind: "focus_set_duration"' in page


def test_corrupt_my_template_is_marked_and_not_selectable():
    types = _read("frontend/src/types/workbench.ts")
    modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")

    assert "invalid?: boolean" in types
    assert "selectableMyTemplates" in modal
    assert "tpl.invalid" in modal
