"""Deterministic inbound mapping engine (no IO)."""

from app.services.events.mapping_engine import MappingSpec, apply_mapping


def test_nested_path_and_type_template():
    spec = MappingSpec(
        external_id="$.data.order.id",
        type_template="order.{$.data.kind}",
        subject="$.data.order.id",
        summary="$.data.note",
        ping_when={"path": "$.data.kind", "equals": "ping"},
    )
    assert apply_mapping({"data": {"kind": "ping", "order": {"id": "1"}}}, spec) == []
    ev = apply_mapping(
        {"data": {"kind": "paid", "order": {"id": "42"}, "note": "ok"}},
        spec,
    )
    assert len(ev) == 1
    assert ev[0].external_id == "42"
    assert ev[0].type == "order.paid"
    assert ev[0].subject == "42"
    assert ev[0].summary == "ok"


def test_summary_truncated_to_200():
    long_note = "x" * 250
    spec = MappingSpec(
        external_id="$.id",
        type_template="evt",
        summary="$.note",
    )
    ev = apply_mapping({"id": "1", "note": long_note}, spec)
    assert len(ev) == 1
    assert ev[0].summary == "x" * 200
    assert len(ev[0].summary) == 200


def test_missing_path_yields_none_fields():
    spec = MappingSpec(
        external_id="$.missing.id",
        type_template="order.{$.data.kind}",
        subject="$.data.order.id",
        summary="$.data.note",
        detail="$.data.detail",
        link="$.data.url",
    )
    ev = apply_mapping({"data": {"kind": "created"}}, spec)
    assert len(ev) == 1
    assert ev[0].external_id is None
    assert ev[0].type == "order.created"
    assert ev[0].subject is None
    assert ev[0].summary is None
    assert ev[0].detail is None
    assert ev[0].link is None


def test_path_without_dollar_prefix():
    """Support plain dotted paths as well as $.a.b for robust handling."""
    spec = MappingSpec(
        external_id="data.order.id",
        type_template="order.{data.kind}",
    )
    ev = apply_mapping({"data": {"kind": "shipped", "order": {"id": "9"}}}, spec)
    assert len(ev) == 1
    assert ev[0].external_id == "9"
    assert ev[0].type == "order.shipped"
