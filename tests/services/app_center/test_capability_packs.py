"""M1 能力包常量表与操作反查。"""

from __future__ import annotations

import pytest

from app.services.app_center.capability_packs import (
    CAPABILITY_PACKS,
    M1_PACK_CODES,
    CapabilityPack,
    pack_codes,
    resolve_pack_for_operation,
)

pytestmark = pytest.mark.no_infrastructure

_OPERATION_BY_PACK = {
    "app.catalog.read": "app_center.catalog_read",
    "app.gate": "app_center.gate",
    "app.invoke": "app_center.invoke",
    "app.external_ticket": "app_center.external_ticket",
    "event.publish": "event.publish",
    "notify.test": "notify.test",
}


def test_m1_pack_codes_match_spec():
    assert M1_PACK_CODES == (
        "app.catalog.read",
        "app.gate",
        "app.invoke",
        "app.external_ticket",
        "event.publish",
        "notify.test",
    )


def test_gate_operation_maps_to_pack():
    assert resolve_pack_for_operation("app_center.gate") == "app.gate"


def test_m1_operations_resolve_to_packs():
    for code, operation in _OPERATION_BY_PACK.items():
        assert resolve_pack_for_operation(operation) == code


def test_unknown_operation_is_unmapped():
    assert resolve_pack_for_operation("app_center.unknown") is None
    assert resolve_pack_for_operation("") is None
    assert resolve_pack_for_operation("  ") is None


def test_pack_catalog_shape():
    assert pack_codes() == M1_PACK_CODES
    assert tuple(CAPABILITY_PACKS) == M1_PACK_CODES
    for code, operation in _OPERATION_BY_PACK.items():
        pack = CAPABILITY_PACKS[code]
        assert isinstance(pack, CapabilityPack)
        assert pack.code == code
        assert pack.title.strip()
        assert isinstance(pack.operations, frozenset)
        assert operation in pack.operations
