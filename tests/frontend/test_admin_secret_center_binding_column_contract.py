"""契约：系统级凭据列表的「绑定」列不能把模型引用数折到下一行。

用户截图反馈：「绑定」列原宽 80px，内容「0 处 模型 1」在 1 字处断行。
这里钉住列宽与单元格 nowrap，防止再退回折行状态。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADMIN_SECRET_CENTER = ROOT / "frontend/src/views/AdminSecretCenter.vue"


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
