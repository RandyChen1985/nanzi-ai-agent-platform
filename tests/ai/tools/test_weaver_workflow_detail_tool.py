"""Tests for get_weaver_workflow_detail — generic Fanwei/Weaver request detail tool."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services.ai.tools.registry import ToolRegistry

pytestmark = pytest.mark.no_infrastructure


def test_get_weaver_workflow_detail_registered_read_only():
    from app.services.ai.grounding.models import EvidenceType
    from app.services.ai.runtime.agentscope.tools import (
        READ_ONLY_TOOL_NAMES,
        infer_runtime_permission_scope,
    )
    from app.services.ai.tools.registry import TOOL_EVIDENCE_TYPES
    from app.services.ai.tools.weaver_workflow_detail_tool import get_weaver_workflow_detail

    assert "get_weaver_workflow_detail" in ToolRegistry._registry
    assert "get_weaver_workflow_detail" in READ_ONLY_TOOL_NAMES
    assert infer_runtime_permission_scope("get_weaver_workflow_detail", "static") == "read"
    assert TOOL_EVIDENCE_TYPES.get("get_weaver_workflow_detail") == frozenset(
        {EvidenceType.INTERNAL_DATA}
    )
    assert "get_weaver_workflow_detail" not in ToolRegistry.TOOLS_WITH_INTERNAL_LLM
    assert getattr(get_weaver_workflow_detail, "name", "") == "get_weaver_workflow_detail"


@pytest.mark.asyncio
async def test_get_weaver_workflow_detail_empty_request_id():
    from app.services.ai.tools.weaver_workflow_detail_tool import get_weaver_workflow_detail

    raw = await get_weaver_workflow_detail.ainvoke({"request_id": "  "})
    payload = json.loads(raw)
    assert payload["ok"] is False
    assert "request_id" in payload["error"]


@pytest.mark.asyncio
async def test_get_weaver_workflow_detail_success_any_workflow(monkeypatch):
    from app.services.ai.tools import weaver_workflow_detail_tool as mod

    record = SimpleNamespace(
        request_id="2107180",
        title="出差申请",
        category="pulsar",
        category_label="金山云出差申请",
        status="pending",
        status_label="加签审批",
        applicant_name="谢阅",
        applicant_id="",
        submitted_at=datetime(2026, 4, 8, tzinfo=timezone.utc),
        fields={"出差说明": "大会", "workflowId": "63"},
        approval_trail=[{"status": "提交"}],
        attachments=[],
        external_url=None,
    )

    async def _oidc(*, secret_key: str):
        return SimpleNamespace(authorization="tok", authorization_mode="public")

    def _client():
        return object()

    async def _fetch(client, *, oidc, request_id, category="pulsar"):
        assert request_id == "2107180"
        return record

    monkeypatch.setattr(mod, "_resolve_portal_oidc_for_tool", _oidc)
    monkeypatch.setattr(
        "app.services.approval.domain.weaver_gateway.build_weaver_client",
        _client,
    )
    monkeypatch.setattr(
        "app.services.approval.domain.weaver_gateway.fetch_detail",
        _fetch,
    )

    raw = await mod.get_weaver_workflow_detail.ainvoke({"request_id": "2107180"})
    payload = json.loads(raw)
    assert payload["ok"] is True
    detail = payload["detail"]
    assert detail["request_id"] == "2107180"
    assert detail["fields"]["出差说明"] == "大会"
    assert detail["workflow_id"] == "63"
    assert detail["approval_trail"]


@pytest.mark.asyncio
async def test_get_weaver_workflow_detail_weaver_error(monkeypatch):
    from app.services.ai.tools import weaver_workflow_detail_tool as mod

    async def _oidc(*, secret_key: str):
        return SimpleNamespace(authorization="tok", authorization_mode="public")

    def _client():
        return object()

    async def _fetch(client, *, oidc, request_id, category="pulsar"):
        raise RuntimeError("流程中心不可用")

    monkeypatch.setattr(mod, "_resolve_portal_oidc_for_tool", _oidc)
    monkeypatch.setattr(
        "app.services.approval.domain.weaver_gateway.build_weaver_client",
        _client,
    )
    monkeypatch.setattr(
        "app.services.approval.domain.weaver_gateway.fetch_detail",
        _fetch,
    )

    raw = await mod.get_weaver_workflow_detail.ainvoke({"request_id": "999"})
    payload = json.loads(raw)
    assert payload["ok"] is False
    assert "流程中心" in payload["error"]


@pytest.mark.asyncio
async def test_internal_precheck_does_not_use_global_oidc(monkeypatch):
    from app.services.ai.tools import weaver_workflow_detail_tool as mod
    from app.services.approval.domain.errors import WeaverUnavailableError
    from app.utils.context import current_user_info

    async def _no_cred(**_kwargs):
        return None

    monkeypatch.setattr(mod, "_resolve_oidc_via_credentials", _no_cred)
    monkeypatch.setenv("KSYUN_OA_PORTAL_OIDC_AUTH", "someone-else-token")
    token = current_user_info.set({"user_id": 42, "internal_precheck": True})
    try:
        with pytest.raises(WeaverUnavailableError, match="执行人已绑定"):
            await mod._resolve_portal_oidc_for_tool(secret_key="oa-portal-oidc")
    finally:
        current_user_info.reset(token)


def test_pick_oidc_from_json_and_plain():
    from app.services.ai.tools.weaver_workflow_detail_tool import _pick_oidc_from_plain

    auth, mode = _pick_oidc_from_plain(
        '{"OidcAuthorization":"abc","OidcAuthorizationMode":"private"}'
    )
    assert auth == "abc"
    assert mode == "private"
    auth2, mode2 = _pick_oidc_from_plain("raw-token")
    assert auth2 == "raw-token"
    assert mode2 == "public"
