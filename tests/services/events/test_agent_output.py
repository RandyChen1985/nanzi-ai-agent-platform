from __future__ import annotations

import json

import pytest

from app.services.events.agent_output import (
    coerce_json_object_text,
    outcome_run_summary,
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


def test_outcome_prefers_content():
    full = '{"decision":"pass","source":{"request_id":"1"}}'
    dispatch = {
        "summary": full[:12],  # 截断残片
        "content": full,
    }
    summary = outcome_run_summary(dispatch)
    assert json.loads(summary)["decision"] == "pass"
