"""契约：元数据数据集列表默认优先显示已启用数据集。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "frontend/src/views/MetadataDatasets.vue").read_text(encoding="utf-8")


def test_dataset_sort_prioritizes_enabled_items_before_secondary_sort():
    sort_logic = SOURCE[SOURCE.index("const compareDatasets"):SOURCE.index("const displayDatasets")]

    assert "const statusPriority = Number(b.status === 1) - Number(a.status === 1)" in sort_logic
    assert "if (sortField.value !== 'status')" in sort_logic
    assert "if (statusPriority !== 0) return statusPriority" in sort_logic
    assert "return [...list].sort(compareDatasets)" in SOURCE


def test_quality_score_sort_and_badge_contract():
    """契约：质量分可排序，卡片与列表两处均展示，并带评分时间与降级提示。"""
    sort_logic = SOURCE[SOURCE.index("const compareDatasets"):SOURCE.index("const displayDatasets")]

    # 排序分支与未评分兜底
    assert "case 'quality_score':" in sort_logic
    assert "a.quality_score ?? -1" in sort_logic
    # 排序字段类型包含 quality_score
    assert "type DatasetSortField" in SOURCE and "| 'quality_score'" in SOURCE
    # 卡片（圆点质量分）与列表（徽标）两处分别展示质量分 + 提示
    grid_start = SOURCE.index("v-else-if=\"viewMode === 'grid'\"")
    list_start = SOURCE.index("<!-- List View", grid_start)
    grid_section = SOURCE[grid_start:list_start]
    list_section = SOURCE[list_start:]
    assert "qualityDotToneClass(ds.quality_score)" in grid_section
    assert "qualityTooltip(ds)" in grid_section
    assert "qualityBadgeClass(ds.quality_score)" in list_section
    assert "qualityTooltip(ds)" in list_section
    # 降级提示与评分时间（后端已写入，前端必须可见）
    assert "degraded" in SOURCE
    assert "quality_scored_at" in SOURCE
