"""按智能体取「已发布版本」的编排模型名：查不到/异常一律返回空串。"""

import pytest


pytestmark = pytest.mark.no_infrastructure


class _Result:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _Session:
    def __init__(self, row):
        self._row = row

    async def execute(self, _stmt):
        return _Result(self._row)


async def test_returns_published_version_model_name():
    from app.services.ai.agent_manager import AgentManagerService

    assert await AgentManagerService.published_agent_model_name(
        _Session(("gpt-4o",)), "agent-1"
    ) == "gpt-4o"


async def test_returns_empty_when_no_version():
    from app.services.ai.agent_manager import AgentManagerService

    assert await AgentManagerService.published_agent_model_name(_Session(None), "agent-1") == ""


async def test_returns_empty_without_agent_id():
    from app.services.ai.agent_manager import AgentManagerService

    assert await AgentManagerService.published_agent_model_name(_Session(("gpt-4o",)), None) == ""


async def test_degrades_to_empty_on_failure():
    from app.services.ai.agent_manager import AgentManagerService

    class _Broken:
        async def execute(self, _stmt):
            raise RuntimeError("boom")

    assert await AgentManagerService.published_agent_model_name(_Broken(), "agent-1") == ""


class _QueueResult:
    def __init__(self, value):
        self._value = value

    def first(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return list(self._value or ())


class _QueueSession:
    def __init__(self, *results):
        self._results = list(results)
        self.statements: list[str] = []

    async def execute(self, stmt):
        self.statements.append(str(stmt))
        return _QueueResult(self._results.pop(0))


async def test_version_lookup_is_scoped_to_the_requested_agent_id():
    from app.services.ai.agent_manager import AgentManagerService

    session = _QueueSession(("gpt-4o",))
    assert await AgentManagerService.published_agent_model_name(
        session, "agent-1", version_id="version-1"
    ) == "gpt-4o"
    assert "ai_agent_versions.agent_id" in session.statements[0]


async def test_agent_default_model_requires_user_access(monkeypatch):
    from app.services.ai.agent_manager import AgentManagerService
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    agent = SimpleNamespace(id="agent-1", is_enabled=True, is_system=True)
    session = _QueueSession(agent)
    monkeypatch.setattr(
        AgentManagerService, "_user_can_execute_agent", AsyncMock(return_value=False)
    )

    assert await AgentManagerService.published_agent_model_name(
        session,
        "agent-1",
        version_id="draft-version",
        user={"id": 7, "user_name": "alice", "role": "user"},
    ) == ""


async def test_non_admin_cannot_bypass_whitelist_with_unpublished_version(monkeypatch):
    from app.services.ai.agent_manager import AgentManagerService
    from app.services.permission_service import PermissionService
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    agent = SimpleNamespace(id="agent-1", is_enabled=True, is_system=True)
    session = _QueueSession(agent, ("gpt-4o", "DRAFT"))
    monkeypatch.setattr(
        AgentManagerService, "_user_can_execute_agent", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(PermissionService, "check_permission", AsyncMock(return_value=False))

    assert await AgentManagerService.published_agent_model_name(
        session,
        "agent-1",
        version_id="draft-version",
        user={"id": 7, "user_name": "alice", "role": "user"},
    ) == ""


async def test_published_version_model_is_exempt_for_accessible_user(monkeypatch):
    from app.services.ai.agent_manager import AgentManagerService
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    agent = SimpleNamespace(id="agent-1", is_enabled=True, is_system=True)
    session = _QueueSession(agent, ("gpt-4o", "PUBLISHED"))
    monkeypatch.setattr(
        AgentManagerService, "_user_can_execute_agent", AsyncMock(return_value=True)
    )

    assert await AgentManagerService.published_agent_model_name(
        session,
        "agent-1",
        version_id="version-1",
        user={"id": 7, "user_name": "alice", "role": "user"},
    ) == "gpt-4o"
