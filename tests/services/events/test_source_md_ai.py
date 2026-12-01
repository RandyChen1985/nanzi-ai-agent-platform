"""AI normalize for event-source Markdown — passthrough + mocked LLM."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.events.source_md import SourceMdError, dumps_source_md, loads_source_md
from app.services.events.source_md_ai import normalize_markdown, render_readable_body

pytestmark = pytest.mark.no_infrastructure


def _valid_md() -> str:
    from app.services.events.source_md import SourceMdDocument

    doc = SourceMdDocument.from_dict(
        {
            "source_key": "demo-ai",
            "name": "AI 源",
            "enabled": True,
            "verify_header": "x-signature",
            "verify_prefix": "sha256=",
            "secret": {"mode": "ref", "hint": "missing"},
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
                }
            ],
            "body": "ok",
        }
    )
    return dumps_source_md(doc)


@pytest.mark.asyncio
async def test_normalize_passthrough_when_already_valid():
    md = _valid_md()
    mock_chat = MagicMock()
    mock_chat.generate_text = AsyncMock(return_value="should-not-run")
    with patch(
        "app.services.events.source_md_ai.get_llm_async",
        new_callable=AsyncMock,
    ) as mock_llm, patch(
        "app.services.events.source_md_ai.chat_client_from_handle",
        return_value=mock_chat,
    ):
        mock_llm.return_value = object()
        out = await normalize_markdown(md)
    assert out == md
    mock_chat.generate_text.assert_not_called()


@pytest.mark.asyncio
async def test_normalize_dirty_prose_via_llm():
    dirty = """
我想接 OA 审批回调。
来源键叫 demo-oa-ai，名字「OA 审批」。
业务 id 在 data.id，类型 oa.approval.{action}，action 在 data.action。
路由给 sys-agent-chat，pattern oa.approval.*。
验签头 x-signature，前缀 sha256=。
"""
    model_json = json.dumps(
        {
            "schema": "nanzi.event_source/v1",
            "source_key": "demo-oa-ai",
            "name": "OA 审批",
            "enabled": True,
            "verify_header": "x-signature",
            "verify_prefix": "sha256=",
            "secret": {"mode": "ref", "hint": "missing"},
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
                }
            ],
            "body": "OA 审批回调",
        },
        ensure_ascii=False,
    )
    mock_chat = MagicMock()
    mock_chat.generate_text = AsyncMock(return_value=model_json)
    with patch(
        "app.services.events.source_md_ai.get_llm_async",
        new_callable=AsyncMock,
    ) as mock_llm, patch(
        "app.services.events.source_md_ai.chat_client_from_handle",
        return_value=mock_chat,
    ):
        mock_llm.return_value = object()
        out = await normalize_markdown(dirty)
    doc = loads_source_md(out)
    assert doc.source_key == "demo-oa-ai"
    assert doc.mapping["external_id"] == "$.data.id"
    assert doc.routes[0].target_agent_id == "sys-agent-chat"
    mock_chat.generate_text.assert_awaited()


@pytest.mark.asyncio
async def test_normalize_dirty_without_llm_raises():
    with patch(
        "app.services.events.source_md_ai.get_llm_async",
        new_callable=AsyncMock,
        return_value=None,
    ):
        with pytest.raises(SourceMdError, match="未配置大模型"):
            await normalize_markdown("随便写点对接说明，没有 frontmatter")


@pytest.mark.asyncio
async def test_render_readable_body_contains_source_key():
    doc = loads_source_md(_valid_md())
    body = await render_readable_body(doc)
    assert "demo-ai" in body
    assert "映射" in body
    assert "外部对接（查结局）" in body
    assert "/api/v1/events/" in body
    assert "给对方看的对接说明" in body
    assert "IP 策略" in body
    assert "paused" in body
    assert "无 `claimed`" in body
