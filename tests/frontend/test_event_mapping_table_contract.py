"""事件来源映射对照表契约：固定平台字段 + 详情页分标签。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
UTIL = ROOT / "frontend/src/utils/eventMappingTable.ts"
DETAIL = ROOT / "frontend/src/views/EventSourceDetail.vue"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_platform_fields_are_fixed_and_labeled_in_chinese():
    src = _read(UTIL)
    for key in (
        "external_id",
        "type_template",
        "subject",
        "summary",
        "detail",
        "link",
        "ping_when",
    ):
        assert f"key: '{key}'" in src or f'key: "{key}"' in src
    assert "业务唯一号" in src
    assert "事件类型" in src
    assert "flattenSamplePaths" in src
    assert "draftToRows" in src
    assert "rowsToDraft" in src


def test_detail_page_uses_system_style_tabs():
    src = _read(DETAIL)
    assert "activeTab" in src
    assert "'access'" in src or '"access"' in src
    assert "'mapping'" in src or '"mapping"' in src
    assert "'routes'" in src or '"routes"' in src
    assert "bg-gray-100" in src
    assert "text-primary" in src
    assert "eventMappingTable" in src
    assert "PLATFORM_MAPPING_FIELDS" in src
    assert "AI 填写" in src or "AI根据" in src or "AI 根据" in src


def test_mapping_verification_gate_helpers_exist():
    util = _read(UTIL)
    assert "evaluateDryRun" in util
    assert "missingPathsInSample" in util
    assert "buildSampleSkeletonFromDraft" in util
    assert "extractMappingPaths" in util
    detail = _read(DETAIL)
    assert "lastDryRunPassed" in detail
    assert "试投通过" in detail or "试投已通过" in detail
    assert "evaluateDryRun" in detail
    assert "missingSamplePaths" in detail
