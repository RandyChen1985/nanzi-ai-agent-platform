"""契约：系统级凭据列表的「绑定」列不能把模型引用数折到下一行。

用户截图反馈：「绑定」列原宽 80px，内容「0 处 模型 1」在 1 字处断行。
这里钉住列宽与单元格 nowrap，防止再退回折行状态。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADMIN_SECRET_CENTER = ROOT / "frontend/src/views/AdminSecretCenter.vue"
INFO_TOOLTIP = ROOT / "frontend/src/components/InfoTooltip.vue"


def test_binding_column_keeps_count_and_model_ref_on_one_line():
    source = ADMIN_SECRET_CENTER.read_text(encoding="utf-8")

    assert '<th class="w-28 px-3 py-2">绑定</th>' in source, (
        "「绑定」列要回到能容纳「0 处 模型 1」的宽度（w-28）"
    )
    marker = "{{ item.binding_count || 0 }} 处"
    start = source.index(marker)
    cell = source[source.rfind("<td", 0, start):start]
    assert "whitespace-nowrap" in cell, (
        "绑定处数与模型引用数必须在同一行，不能被单元格宽度折断"
    )


def test_grant_scope_has_question_mark_explainer():
    """授权范围只统计 SecretGrant，需要 ? 号弹层解释模型管理不依赖这列授权。"""
    source = ADMIN_SECRET_CENTER.read_text(encoding="utf-8")

    assert "import InfoTooltip from '../components/InfoTooltip.vue'" in source
    assert source.count("<InfoTooltip") >= 2
    assert ':text="grantScopeHint"' in source
    assert "SecretGrant" in source
    assert "模型管理是平台级绑定" in source
    assert "也不会有任何调用能用到它们" not in source


def test_grant_scope_tooltip_escapes_horizontal_scroll_clipping():
    """表头在 overflow-x-auto 容器里，absolute 气泡会被 1-2 行表格裁掉。"""
    source = ADMIN_SECRET_CENTER.read_text(encoding="utf-8")
    marker = '<InfoTooltip class="text-gray-400" align="left" placement="bottom" :text="grantScopeHint"'
    assert marker + " use-fixed" in source
    tooltip = INFO_TOOLTIP.read_text(encoding="utf-8")
    assert "useFixed" in tooltip
    assert "position: fixed" in tooltip


def test_grant_scope_tooltip_opens_downward_inside_scroll_container():
    """表头包在 overflow-x-auto 里，气泡向上会被容器裁掉；表头这个入口必须向下弹。"""
    source = ADMIN_SECRET_CENTER.read_text(encoding="utf-8")
    start = source.index('<th class="w-28 px-3 py-2">')
    header = source[start : source.index("</th>", start)]

    assert 'placement="bottom"' in header
    assert "placement" in INFO_TOOLTIP.read_text(encoding="utf-8")
