"""Event-source MD codec — round-trip, redact, schema validation."""

from __future__ import annotations

import pytest

from app.services.events.source_md import (
    SOURCE_MD_SCHEMA,
    SourceMdDocument,
    SourceMdError,
    dumps_source_md,
    loads_source_md,
    redact_secret_for_export,
)

pytestmark = pytest.mark.no_infrastructure


def _doc(**overrides):
    base = {
        "source_key": "demo-oa",
        "name": "OA 审批",
        "description": "demo",
        "enabled": True,
        "verify_header": "x-signature",
        "verify_prefix": "sha256=",
        "secret_ref": "plaintext:whsec_secret",
        "mapping": {
            "external_id": "$.data.id",
            "type_template": "oa.approval.{$.data.action}",
        },
        "routes": [
            {
                "type_pattern": "oa.approval.*",
                "dispatch_mode": "direct",
                "target_agent_id": "sys-agent-chat",
                "priority": 100,
                "enabled": True,
                "prompt_template": None,
            }
        ],
        "body": "## 说明\n对接 OA。\n",
    }
    base.update(overrides)
    return SourceMdDocument.from_dict(base)


def test_round_trip_without_plaintext_secret():
    md = dumps_source_md(_doc(), include_secret=False)
    assert "whsec_secret" not in md
    assert "nanzi.event_source/v1" in md
    parsed = loads_source_md(md)
    assert parsed.source_key == "demo-oa"
    assert parsed.name == "OA 审批"
    assert parsed.mapping["external_id"] == "$.data.id"
    assert len(parsed.routes) == 1
    assert parsed.routes[0].target_agent_id == "sys-agent-chat"
    assert parsed.secret.get("mode") == "ref"
    assert "whsec" not in str(parsed.secret)


def test_include_secret_exports_plaintext():
    md = dumps_source_md(_doc(), include_secret=True)
    assert "whsec_secret" in md
    parsed = loads_source_md(md)
    assert parsed.secret.get("mode") == "plaintext"
    assert parsed.secret.get("value") == "whsec_secret"


def test_redact_secret_for_export_enc_ref():
    out = redact_secret_for_export("enc:v1:deadbeef")
    assert out["mode"] == "ref"
    assert out.get("hint") == "configured"


def test_redact_secret_missing():
    out = redact_secret_for_export(None)
    assert out["mode"] == "ref"
    assert out.get("hint") == "missing"


def test_loads_rejects_wrong_schema():
    bad = "---\nschema: other/v1\nsource_key: x\nname: y\nmapping:\n  external_id: a\n  type_template: b\nroutes: []\n---\n"
    with pytest.raises(SourceMdError, match="schema"):
        loads_source_md(bad)


def test_loads_requires_mapping_keys():
    bad = (
        f"---\nschema: {SOURCE_MD_SCHEMA}\nsource_key: x\nname: y\n"
        "mapping:\n  external_id: a\nroutes: []\n---\n"
    )
    with pytest.raises(SourceMdError, match="type_template"):
        loads_source_md(bad)


def test_body_preserved():
    md = dumps_source_md(_doc(body="自定义正文\n"))
    parsed = loads_source_md(md)
    assert "自定义正文" in parsed.body
