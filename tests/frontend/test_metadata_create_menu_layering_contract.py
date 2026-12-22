"""数据集页「新建」下拉菜单层级契约：不能被卡片 RAG 徽标等低层元素遮挡。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
METADATA_DATASETS = ROOT / "frontend/src/views/MetadataDatasets.vue"


def test_create_menu_toolbar_stacking_context_is_above_card_badges():
    src = METADATA_DATASETS.read_text(encoding="utf-8")

    # 工具栏容器提升到 z-30（高于卡片内 RAG 徽标的 z-10），否则同级 z-10 时
    # DOM 靠后的 RAG 徽标会盖住「新建」下拉菜单的一部分
    toolbar_marker = "relative z-30 flex w-full flex-col gap-2.5"
    menu_marker = "absolute right-0 z-20 mt-1.5 w-48 rounded-xl"
    assert toolbar_marker in src
    assert menu_marker in src
    # 菜单在工具栏容器之后渲染（位于同一容器内部），受其 z-30 stacking context 保护
    assert src.index(toolbar_marker) < src.index(menu_marker)
    # 专门锁「新建」下拉（v-if="showCreateMenu"）自身仍带 z-20 菜单类，避免只靠治理菜单满足 marker
    create_at = src.index('v-if="showCreateMenu"')
    assert src.index(toolbar_marker) < create_at
    assert menu_marker in src[create_at : create_at + 260]
    # 卡片 RAG 徽标仍为 z-10：工具栏的 z-30 必须明确高于它
    assert "shadow-sm z-10" in src
    # 不能退回旧层级（工具栏与卡片徽标同为 z-10 时会被遮挡）
    assert "relative z-10 flex w-full flex-col gap-2.5" not in src
