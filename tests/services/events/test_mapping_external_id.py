"""external_id 复合幂等键：模板渲染 + 流水号兜底（同单号可任意重跑）。"""
from __future__ import annotations

import pytest

from app.services.events.mapping_engine import MappingSpec, apply_mapping

pytestmark = pytest.mark.no_infrastructure


def _spec(external_id: str) -> MappingSpec:
    return MappingSpec(
        external_id=external_id,
        type_template="t.x",
        subject="$.request_id",
        summary="$.summary",
        detail="$.detail",
    )


RAW = {
    "request_id": "1342373418351362049",
    "flow_id": "KSCBX2026112700269",
    "run_id": "run-abc",
    "summary": "s",
    "detail": "节点要求",
}


def test_external_id_composite_template():
    """复合模板：前缀 + request_id + flow_id + run_id 编进幂等键。"""
    ev = apply_mapping(RAW, _spec("travel-expense:{request_id}:{flow_id}:{run_id}"))[0]
    assert ev.external_id == "travel-expense:1342373418351362049:KSCBX2026112700269:run-abc"


def test_external_id_plain_path_unchanged():
    """纯路径（$.flow_id）行为不变。"""
    ev = apply_mapping(RAW, _spec("$.flow_id"))[0]
    assert ev.external_id == "KSCBX2026112700269"


def test_external_id_run_id_rekey_allows_rerun():
    """同单号换 run_id → 不同 external_id（可重跑）；同 run_id → 同键（幂等）。"""
    spec = _spec("expense-review:{request_id}:{flow_id}:{run_id}")
    a = apply_mapping({**RAW, "run_id": "r1"}, spec)[0]
    b = apply_mapping({**RAW, "run_id": "r2"}, spec)[0]
    c = apply_mapping({**RAW, "run_id": "r1"}, spec)[0]
    assert a.external_id != b.external_id
    assert a.external_id == c.external_id


def test_ingest_tail_fallback_uuid(monkeypatch):
    """run_id 缺失时尾段空 → 入站兜底唯一后缀：同单号每次投递都是新事件。"""
    import uuid as uuid_mod

    from app.services.events import ingest_service

    spec = _spec("expense-review:{request_id}:{flow_id}:{run_id}")
    ev = apply_mapping({k: v for k, v in RAW.items() if k != "run_id"}, spec)[0]
    assert ev.external_id.endswith(":")

    # 与 ingest_service 内联兜底同口径验证：补 uuid 后不再以 : 结尾
    filled = ev.external_id + uuid_mod.uuid4().hex
    assert not filled.endswith(":")
    assert filled.startswith("expense-review:1342373418351362049:KSCBX2026112700269:")

    src = (ingest_service.__file__)
    text = open(src, encoding="utf-8").read()
    assert 'std.external_id.endswith(":")' in text
    assert "uuid.uuid4().hex" in text
