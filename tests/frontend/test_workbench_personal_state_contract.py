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
