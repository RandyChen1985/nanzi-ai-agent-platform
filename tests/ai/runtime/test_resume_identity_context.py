"""契约：工具确认 / 外部执行「恢复轮」必须重建 ``current_user_info``。

恢复轮是**新的 HTTP 请求协程**：``chat_completion_stream`` 在开头发起的
``current_user_info.set(user_info)`` 属于挂起前那个协程的上下文，恢复请求的
contextvar 是空的。``restore_runner_execution_context`` 原来只重建了
``AgentContext``（``get_myinfo``、运行时权限判定读它），没重建
``app.utils.context.current_user_info``——而 ``create_skills`` /
``write_skill_file`` / ``import_skill_from_sandbox``、凭据注入、占位符替换等
都读后者。

后果：默认 ``approval_mode="ask"`` 时 ``create_skills`` 必然先挂起等确认，
用户点「允许」后工具在恢复轮里执行，于是读不到身份，直接返回
「未在当前会话中检测到有效的用户身份，无法创建个人技能。」——而同一轮的
``get_myinfo`` 能正常返回账号（它读 AgentContext），看上去像「工具侧校验坏了」。
"""

from types import SimpleNamespace

import pytest

from app.services.ai.runtime.agentscope.pending_store import PendingAgentScopeSnapshot
from app.services.ai.runtime.agentscope.resume import AgentScopeResumeHandler

pytestmark = [pytest.mark.asyncio, pytest.mark.no_infrastructure]

SKILL_MD = (
    "---\n"
    "name: 演示技能\n"
    "description: 恢复轮回归用例\n"
    "---\n"
    "\n1. 执行演示动作。\n"
)

USER_INFO = {
    "user_id": 1881,
    "id": 1881,
    "user_name": "001881",
    "role": "admin",
}


@pytest.fixture(autouse=True)
def _clean_user_info_context():
    """断言前后都清空 ContextVar，避免用例之间互相污染。"""
    from app.utils.context import current_user_info

    token = current_user_info.set(None)
    try:
        yield
    finally:
        current_user_info.reset(token)


class _FakeAgentService:
    async def _resolve_runtime_model_info_safe(self, **kwargs):
        return None

    async def _runtime_context_metadata(self, *args, **kwargs):
        return None


def _runner(user_info=None) -> SimpleNamespace:
    return SimpleNamespace(
        config=SimpleNamespace(agent_id="a1"),
        user_info=user_info,
        conversation_id="c1",
        trace_buffer=[],
        execution_options={},
    )


def _pending() -> SimpleNamespace:
    snapshot = PendingAgentScopeSnapshot(
        request_id="req-1",
        kind="permission",
        user_id=str(USER_INFO["user_id"]),
        conversation_id="c1",
        trace_id="trace-1",
        reply_id="reply-1",
        agent_name="GeneralAgent",
        tool_call={"id": "call_1", "name": "create_skills", "input": "{}"},
        agent_state={},
        stream_state={},
        runner_context={},
    )
    return SimpleNamespace(snapshot=snapshot, state={})


@pytest.fixture
def _stub_setup_context(monkeypatch):
    """``setup_context`` 会查库拿可访问知识库，这里换成只记录入参的实现。"""
    from app.services.ai.context_manager import AgentContextManager

    captured: dict = {}

    async def _fake_setup_context(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(AgentContextManager, "setup_context", _fake_setup_context)
    return captured


@pytest.fixture
def primed_calls(monkeypatch):
    """把恢复轮的三次预热换成记录器：断言「预热了什么」而不真去查库/查 Redis。"""
    recorded: list[tuple[str, dict]] = []

    async def _forbidden(*args, **kwargs):
        recorded.append(("forbidden", {"args": args, **kwargs}))

    async def _acl(user_info):
        recorded.append(("acl", {"user_info": user_info}))

    async def _admin(user_info):
        recorded.append(("admin", {"user_info": user_info}))

    monkeypatch.setattr(
        "app.services.ai.skills.policy.prime_forbidden_skill_cache", _forbidden
    )
    monkeypatch.setattr("app.services.fs_share_access.prime_acl_snapshot", _acl)
    monkeypatch.setattr(
        "app.services.ai.skills.platform_admin.prime_platform_skill_admin", _admin
    )
    return recorded


@pytest.fixture
def personal_skills_root(tmp_path, monkeypatch):
    """把个人技能根指向临时目录，并放行路径校验。"""
    from app.services.ai.tools import system_executive_tools as exec_tools

    root = tmp_path / "personal" / "skills"
    root.mkdir(parents=True)
    monkeypatch.setattr(exec_tools, "validate_safe_path", lambda path: path)
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda user_info: str(root),
    )
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.resolve_personal_skill_dir",
        lambda skills_dir, skill_id: None,
    )
    return root


async def test_resume_restores_current_user_info(_stub_setup_context, primed_calls):
    """恢复轮重建运行上下文时，必须把当前用户重新绑到 current_user_info 上。"""
    from app.utils.context import current_user_info

    await AgentScopeResumeHandler.restore_runner_execution_context(
        _FakeAgentService(), _runner(user_info=dict(USER_INFO)), _pending()
    )

    restored = current_user_info.get()
    assert restored, "恢复轮没有重建 current_user_info：读它的工具会误判为无身份"
    assert restored.get("user_id") == USER_INFO["user_id"]


async def test_create_skills_works_after_resume_restore(
    _stub_setup_context, personal_skills_root, primed_calls
):
    """恢复轮里的 create_skills 必须能真正落盘（不能返回「未检测到用户身份」）。"""
    from app.services.ai.tools import system_executive_tools as exec_tools

    await AgentScopeResumeHandler.restore_runner_execution_context(
        _FakeAgentService(), _runner(user_info=dict(USER_INFO)), _pending()
    )

    result = exec_tools.create_skills.func(
        skill_id="resume-demo",
        name="演示技能",
        description="恢复轮回归用例",
        skill_md_content=SKILL_MD,
    )

    assert "未在当前会话中检测到有效的用户身份" not in result
    assert "NANZI_SKILL_CREATED:" in result
    assert (personal_skills_root / "resume-demo" / "SKILL.md").is_file()


async def test_resume_without_user_info_keeps_context_empty(_stub_setup_context):
    """拿不到 user_info 时不猜身份：保持原有「无身份」语义。"""
    from app.utils.context import current_user_info

    await AgentScopeResumeHandler.restore_runner_execution_context(
        _FakeAgentService(), _runner(user_info=None), _pending()
    )

    assert not current_user_info.get()


async def test_permission_resume_stream_binds_identity_before_tools_run(
    monkeypatch, _stub_setup_context, personal_skills_root, primed_calls
):
    """走真实恢复流：工具（这里是 runner 的恢复生成器）跑起来时身份必须已就位。

    前两条用例只钉住 ``restore_runner_execution_context`` 这个 helper，这条钉住
    「恢复流确实会调用它、且发生在任何工具执行之前」——helper 被绕过时也能拦住。
    """
    import contextlib
    from unittest.mock import AsyncMock

    from app.services.ai.agent_service import AgentService
    from app.services.ai.runtime.agentscope import resume as resume_module
    from app.services.ai.runtime.agentscope.confirmations import (
        PendingAgentScopeConfirmation,
        pending_agentscope_confirmations,
    )
    from app.services.ai.tools import system_executive_tools as exec_tools
    from app.utils.context import current_user_info

    seen: dict[str, str] = {}
    snapshot = _pending().snapshot
    confirmation = PendingAgentScopeConfirmation.from_snapshot(snapshot)

    class _StreamingRunner:
        """恢复时要跑的那段「工具」：确认身份有没有就位，并真的调一次 create_skills。"""

        def __init__(self) -> None:
            self.config = SimpleNamespace(agent_id="a1", agent_name="GeneralAgent")
            self.conversation_id = "c1"
            self.trace_buffer = []
            self.execution_options = {}
            self.user_info = dict(USER_INFO)

        async def resume_agentscope_native_confirmation(self, pending, *, confirmed=True):
            seen["user_info"] = str(current_user_info.get())
            result = exec_tools.create_skills.func(
                skill_id="resume-stream-demo",
                name="演示技能",
                description="恢复流回归用例",
                skill_md_content=SKILL_MD,
            )
            seen["create_skills"] = result
            yield {"type": "answer_delta", "content": "已创建。"}

    @contextlib.asynccontextmanager
    async def _noop_context(*args, **kwargs):
        yield None

    async def _peek(*args, **kwargs):
        return confirmation

    async def _pop(*args, **kwargs):
        return confirmation

    monkeypatch.setattr(resume_module, "track_conversation_run", _noop_context)
    monkeypatch.setattr(resume_module.conversation_run_lane, "hold", _noop_context)
    monkeypatch.setattr(pending_agentscope_confirmations, "peek_async", _peek)
    monkeypatch.setattr(pending_agentscope_confirmations, "pop_async", _pop)
    monkeypatch.setattr(
        resume_module.AgentScopeResumeHandler,
        "build_agentscope_runner_from_pending",
        classmethod(lambda cls, pending, **kwargs: _StreamingRunner()),
    )
    monkeypatch.setattr(
        AgentService, "_resolve_runtime_model_info_safe", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        AgentService, "_runtime_context_metadata", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        AgentService, "_quota_block_message", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        "app.services.ai.agent_service._should_persist_turn_history",
        lambda *args, **kwargs: False,
    )
    monkeypatch.setattr(
        resume_module.AuditManager, "log_transaction", AsyncMock(return_value=True)
    )

    stream = AgentService().resume_agentscope_permission_stream(
        permission_request_id="req-1",
        confirmed=True,
        user_info=dict(USER_INFO),
    )
    async for _chunk in stream:
        pass

    assert seen.get("user_info"), "恢复流里工具执行时 current_user_info 为空"
    assert str(USER_INFO["user_id"]) in seen["user_info"]
    assert "未在当前会话中检测到有效的用户身份" not in seen["create_skills"]
    assert "NANZI_SKILL_CREATED:" in seen["create_skills"]
    assert (personal_skills_root / "resume-stream-demo" / "SKILL.md").is_file()

    # 恢复流不仅要绑身份，还要补主执行流那三次「同步读缓存」预热（禁用技能 / 团队空间 ACL /
    # 平台技能管理权限），否则跨进程恢复时禁用判定会 fail-open、管理员装全局技能会被拒。
    primed = {name for name, _kwargs in primed_calls}
    assert primed == {"forbidden", "acl", "admin"}, f"恢复流预热不完整：{primed}"
    forbidden_kwargs = next(kwargs for name, kwargs in primed_calls if name == "forbidden")
    assert forbidden_kwargs.get("max_age_seconds") == 0, "禁用技能预热必须强制刷新"


async def test_warm_sync_gate_caches_passes_user_and_forces_refresh(primed_calls):
    """预热口径：禁用技能强制刷新（max_age_seconds=0），ACL 与技能管理权限吃同一份身份。"""
    await AgentScopeResumeHandler.warm_sync_gate_caches(dict(USER_INFO))

    by_name = {name: kwargs for name, kwargs in primed_calls}
    assert set(by_name) == {"forbidden", "acl", "admin"}
    assert by_name["forbidden"]["user_info"] == USER_INFO
    assert by_name["forbidden"]["max_age_seconds"] == 0
    assert by_name["acl"]["user_info"] == USER_INFO
    assert by_name["admin"]["user_info"] == USER_INFO


async def test_warm_sync_gate_caches_isolates_failures(monkeypatch, primed_calls):
    """任一预热失败都不能拖垮另外两个，也不能把恢复流程抛崩。"""

    async def _boom(*args, **kwargs):
        raise RuntimeError("permission service down")

    monkeypatch.setattr("app.services.ai.skills.policy.prime_forbidden_skill_cache", _boom)

    await AgentScopeResumeHandler.warm_sync_gate_caches(dict(USER_INFO))

    assert {name for name, _kwargs in primed_calls} == {"acl", "admin"}


async def test_warm_sync_gate_caches_skips_without_identity(primed_calls):
    """无身份就不预热：让判定留在各自的既定方向上，不拿别人的身份去查。"""
    await AgentScopeResumeHandler.warm_sync_gate_caches(None)

    assert primed_calls == []
