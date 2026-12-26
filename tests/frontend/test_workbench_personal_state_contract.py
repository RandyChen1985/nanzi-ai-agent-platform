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


def test_notes_and_focus_widgets_use_account_state_not_widget_config():
    notes = _read("frontend/src/components/workbench/WorkbenchNotesWidget.vue")
    focus = _read("frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    page = _read("frontend/src/views/PersonalWorkbench.vue")

    assert "WorkbenchPersonalState" in notes
    assert "props.widget.config?.items" not in notes
    assert '@update-widget' not in notes
    assert "personal.addTodo(" in notes
    assert "personal.toggleTodo(" in notes
    assert "personal.deleteTodo(" in notes

    assert "WorkbenchPersonalState" in focus
    assert "props.widget.config?.milestones" not in focus
    assert '@update-widget' not in focus
    assert "focus.value.ends_at" in focus
    assert "personal.startFocus()" in focus
    assert "personal.pauseFocus()" in focus
    assert "personal.resetFocus()" in focus
    assert "personal.addMilestone(" in focus
    assert "personal.deleteMilestone(" in focus

    assert ":personal=\"personal\"" in canvas
    assert "useWorkbenchPersonalState" in page
    assert "personal.load()" in page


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

    assert "minutes !== personal.focus.duration_minutes" in page
    assert "personal.loaded" in page
    assert "focus_minutes: personal.focus.duration_minutes" in page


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
    assert "window.location.reload()" in page


def test_corrupt_my_template_is_marked_and_not_selectable():
    types = _read("frontend/src/types/workbench.ts")
    modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")

    assert "invalid?: boolean" in types
    assert "selectableMyTemplates" in modal
    assert "tpl.invalid" in modal
