from __future__ import annotations

import json

import pytest

from app.services.events.agent_output import (
    coerce_json_object_text,
    outcome_run_ext,
    outcome_run_output,
    persist_agent_output_text,
)

pytestmark = pytest.mark.no_infrastructure


def test_coerce_json_object_from_fence_and_prose():
    raw = '前言\n```json\n{"a": 1, "b": "中文"}\n```\n后记'
    out = coerce_json_object_text(raw)
    assert out is not None
    assert json.loads(out) == {"a": 1, "b": "中文"}
    assert "```" not in out


def test_persist_keeps_plain_text():
    assert persist_agent_output_text("整理完了") == "整理完了"


def test_outcome_prefers_output():
    full = '{"decision":"pass","source":{"request_id":"1"}}'
    dispatch = {
        "summary": full[:12],  # 历史数据截断残片
        "content": full[:12],  # 历史数据截断残片
        "output": full,
    }
    output = outcome_run_output(dispatch)
    assert json.loads(output)["decision"] == "pass"


def test_outcome_falls_back_to_legacy_keys():
    """历史数据只有 content / summary 双写键时仍可读。"""
    full = '{"decision":"pass"}'
    assert json.loads(outcome_run_output({"content": full}))["decision"] == "pass"
    assert json.loads(outcome_run_output({"summary": full}))["decision"] == "pass"


def test_outcome_ext_passthrough():
    assert outcome_run_ext({"output_ext": {"k": 1}}) == {"k": 1}
    assert outcome_run_ext({"output": "x"}) is None
