"""目录常驻：可用集合构造、预算渲染与配置。

目录是「每轮 system prompt 里常驻的可用技能清单」，不是工具返回。这里锁住：
权限过滤沿用 list_skill_metas 的口径；预算先保 name + skill_id，再补描述；
排序稳定且个人优先。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai.skill_resolver import clear_skill_meta_cache
from app.services.ai.skills import catalog as catalog_module

pytestmark = pytest.mark.no_infrastructure


def _write_skill(root, skill_id: str, *, name: str, description: str, enabled: bool = True):
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\nenabled: {str(enabled).lower()}\n---\n\n# Workflow\n",
        encoding="utf-8",
    )
    return skill_dir


@pytest.fixture(autouse=True)
def _clear_skill_meta_cache():
    clear_skill_meta_cache()
    yield
    clear_skill_meta_cache()


@pytest.mark.asyncio
async def test_resolve_skill_catalog_policy_reads_config_and_falls_back(monkeypatch):
    values = {
        "skill_catalog_max_chars": "5200",
        "skill_catalog_desc_chars": "80",
        "skill_catalog_max_entries": "30",
    }
    seen = []

    async def fake_get(key, default=None):
        seen.append(key)
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    policy = await catalog_module.resolve_skill_catalog_policy()
    assert policy == {"max_chars": 5200, "desc_chars": 80, "max_entries": 30}
    assert set(seen) == {
        "skill_catalog_max_chars",
        "skill_catalog_desc_chars",
        "skill_catalog_max_entries",
    }

    async def bad_get(key, default=None):
        return {"skill_catalog_max_chars": "not-a-number", "skill_catalog_desc_chars": "0"}.get(
            key, default
        )

    monkeypatch.setattr("app.services.config_service.ConfigService.get", bad_get)
    policy = await catalog_module.resolve_skill_catalog_policy()
    assert policy["max_chars"] == 4000
    assert 20 <= policy["desc_chars"] <= 500  # 非法 0 不能逃过下限
    assert policy["max_entries"] == 50


@pytest.mark.asyncio
async def test_build_entries_respects_enabled_forbidden_and_agent_allowlist(tmp_path, monkeypatch):
    _write_skill(tmp_path, "alpha", name="Alpha 技能", description="处理 alpha")
    _write_skill(tmp_path, "beta", name="Beta 技能", description="处理 beta")
    _write_skill(tmp_path, "gamma", name="Gamma 技能", description="处理 gamma", enabled=False)
    _write_skill(tmp_path, "forbidden-one", name="Forbidden 技能", description="被权限禁用")
    _write_skill(tmp_path, "delta", name="Delta 技能", description="处理 delta")

    from app.core.config import Settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Settings, "SKILLS_DIR", str(tmp_path))
        forbidden_mock = AsyncMock(return_value={"forbidden-one"})
        mp.setattr(
            catalog_module,
            "get_forbidden_skill_ids",
            forbidden_mock,
        )
        mp.setattr(
            catalog_module,
            "load_user_published_skill_lineage_safe",
            AsyncMock(
                return_value={"personal_to_platform": {}, "platform_to_personal": {}}
            ),
        )

        # 未自定义白名单：除 enabled=false 与被禁项外都可见。
        entries = await catalog_module.build_skill_catalog_entries(
            user_info=None,
            agent_config=SimpleNamespace(agent_id="catalog-test-agent", skills_custom=False, skills=[]),
        )
        ids = [e["id"] for e in entries]
        assert "gamma" not in ids
        assert "forbidden-one" not in ids
        assert set(ids) == {"alpha", "beta", "delta"}
        # 禁用集合是「用户 × 智能体」维度：必须传目标 config 的 agent_id，不能靠当前 ctx 兜底。
        assert forbidden_mock.await_args.kwargs.get("explicit_agent_id") == "catalog-test-agent"

        # 自定义白名单同时约束公共技能；白名单外的 delta 也要消失。
        entries = await catalog_module.build_skill_catalog_entries(
            user_info=None,
            agent_config=SimpleNamespace(agent_id="catalog-test-agent", skills_custom=True, skills=["alpha"]),
        )
        assert {e["id"] for e in entries} == {"alpha"}


@pytest.mark.asyncio
async def test_build_entries_puts_personal_first_and_sorts_stably(tmp_path, monkeypatch):
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "bravo", name="Bravo 平台技能", description="平台 B")
    _write_skill(global_root, "alpha", name="Alpha 平台技能", description="平台 A")
    _write_skill(personal_root, "zeta", name="Zeta 个人技能", description="个人 Z")
    _write_skill(personal_root, "eta", name="Eta 个人技能", description="个人 E")
    _write_skill(personal_root, "alpha", name="Alpha 个人技能", description="个人 A")

    from app.core.config import Settings

    mp = pytest.MonkeyPatch()
    mp.setattr(Settings, "SKILLS_DIR", str(global_root))
    mp.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )
    mp.setattr(
        catalog_module,
        "get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )
    mp.setattr(
        catalog_module,
        "load_user_published_skill_lineage_safe",
        AsyncMock(return_value={"personal_to_platform": {}, "platform_to_personal": {}}),
    )
    try:
        entries = await catalog_module.build_skill_catalog_entries(
            user_info={"user_id": 1},
            agent_config=SimpleNamespace(skills_custom=False, skills=[]),
        )
    finally:
        mp.undo()

    assert [e["id"] for e in entries] == ["alpha", "eta", "zeta", "bravo"]
    assert entries[0]["name"] == "Alpha 个人技能"  # 同 ID 时个人覆盖平台
    assert entries[0]["scope"] == "personal"
    assert [e["scope"] for e in entries[:3]] == ["personal", "personal", "personal"]


def test_render_catalog_caps_description_and_always_keeps_name_and_id():
    entries = [
        {
            "id": f"skill-{i}",
            "name": f"技能{i}",
            "scope": "personal",
            "description": "描述" * 60,
        }
        for i in range(20)
    ]
    rendered = catalog_module.render_skill_catalog(
        entries, max_chars=800, desc_chars=20, max_entries=50
    )

    assert 0 < rendered.listed < rendered.total
    assert rendered.chars <= 800
    for item in entries[: rendered.listed]:
        assert item["id"] in rendered.text
        assert item["name"] in rendered.text
    assert rendered.name_only > 0
    assert rendered.with_description + rendered.name_only == rendered.listed
    assert "…" in rendered.text  # 单条描述按 desc_chars 截断
    assert "list_available_skills(keyword" in rendered.text
    assert "未列出≠不存在" in rendered.text


def test_render_catalog_hidden_count_and_max_entries():
    entries = [
        {"id": "a", "name": "技能A", "scope": "global", "description": "A 描述"},
        {"id": "b", "name": "技能B", "scope": "global", "description": "B 描述"},
        {"id": "c", "name": "技能C", "scope": "global", "description": "C 描述"},
    ]
    rendered = catalog_module.render_skill_catalog(
        entries, max_chars=4000, desc_chars=100, max_entries=2
    )

    assert rendered.total == 3
    assert rendered.listed == 2
    assert rendered.hidden == 1
    assert "另有 1 个未列出" in rendered.text
    assert "技能C" not in rendered.text
    assert "read_skill_instruction" in rendered.text


def test_render_catalog_all_listed_has_no_truncation_banner():
    entries = [{"id": "a", "name": "技能A", "scope": "global", "description": "A 描述"}]
    rendered = catalog_module.render_skill_catalog(
        entries, max_chars=4000, desc_chars=100, max_entries=50
    )
    assert rendered.listed == 1
    assert rendered.hidden == 0
    assert "以上已列 1 个，均已列出" in rendered.text
    assert "list_available_skills(keyword" not in rendered.text
    assert "：A 描述" in rendered.text


def test_render_catalog_description_cap_includes_ellipsis():
    entries = [
        {"id": "a", "name": "技能A", "scope": "global", "description": "描述" * 30},
    ]
    rendered = catalog_module.render_skill_catalog(
        entries, max_chars=4000, desc_chars=20, max_entries=50
    )
    desc = next(
        line.split("：", 1)[1]
        for line in rendered.text.splitlines()
        if line.startswith("- ") and "：" in line
    )
    assert len(desc) == 20
    assert desc.endswith("…")


def test_render_catalog_tries_later_shorter_entry_after_oversized_line():
    entries = [
        {"id": "huge", "name": "超长" * 400, "scope": "personal", "description": ""},
        {"id": "ab", "name": "AB 技能", "scope": "global", "description": ""},
    ]
    rendered = catalog_module.render_skill_catalog(
        entries, max_chars=800, desc_chars=20, max_entries=50
    )
    # 第一条 name 太长放不下，不能因此直接 break 把后面更短的 AB 也丢掉。
    assert rendered.listed == 1
    assert rendered.hidden == 1
    assert "skill_id: ab" in rendered.text
    assert "skill_id: huge" not in rendered.text


@pytest.mark.asyncio
async def test_read_skill_instruction_remembers_recent_skill_for_followup(tmp_path):
    """目录→read 是新的主路径，读成功后必须记进会话级最近技能，下一轮追问才接得上。"""
    from unittest.mock import patch

    from app.core.context import AgentContext, set_agent_context
    from app.services.ai.skills.injector import (
        clear_recent_session_skills_cache,
        get_recent_session_skills,
    )
    from app.services.ai.tools.system_executive_tools import read_skill_instruction
    from app.utils.context import current_user_info

    clear_skill_meta_cache()
    clear_recent_session_skills_cache()
    _write_skill(tmp_path, "followup-skill", name="追问延续技能", description="用来验证读后记最近技能")
    _write_skill(tmp_path, "followup-skill-2", name="追问延续技能二", description="同轮连续读取保留前一个")
    user_info = {"user_id": 9, "user_name": "carol"}
    token = current_user_info.set(user_info)
    set_agent_context(
        AgentContext(
            agent_id="agent-1",
            agent_name="helper",
            conversation_id="conv-catalog-followup",
            user_id=9,
        )
    )
    try:
        with (
            patch("app.core.config.Settings.SKILLS_DIR", str(tmp_path)),
            patch(
                "app.services.ai.skills.policy.get_forbidden_skill_ids",
                AsyncMock(return_value=set()),
            ),
            patch(
                "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
                AsyncMock(),
            ),
        ):
            result = await read_skill_instruction.ainvoke({"skill_id": "followup-skill"})
            second = await read_skill_instruction.ainvoke({"skill_id": "followup-skill-2"})

        assert "技能读取成功" in result
        assert "技能读取成功" in second
        # 后读的放最前，但不能把同一轮先读的覆盖掉。
        assert get_recent_session_skills(user_info, "conv-catalog-followup") == (
            "followup-skill-2",
            "followup-skill",
        )
    finally:
        current_user_info.reset(token)
        set_agent_context(None)
        clear_recent_session_skills_cache()


@pytest.mark.asyncio
async def test_read_skill_instruction_emits_frontend_skill_enabled_log(tmp_path):
    """目录选中→read 的主路径也要发前端认得的「已启用技能」日志（skillFlowBadges）。"""
    import asyncio
    from unittest.mock import patch

    from app.core.context import AgentContext, set_agent_context
    from app.services.ai.tools.system_executive_tools import read_skill_instruction
    from app.utils.context import current_user_info

    clear_skill_meta_cache()
    _write_skill(tmp_path, "auto-skill", name="自动选中技能", description="目录里被模型选中的技能")
    queue: asyncio.Queue = asyncio.Queue()
    user_info = {"user_id": 9, "user_name": "carol"}
    token = current_user_info.set(user_info)
    set_agent_context(
        AgentContext(
            agent_id="agent-1",
            agent_name="helper",
            conversation_id="conv-catalog-log",
            user_id=9,
            event_queue=queue,
        )
    )
    try:
        with (
            patch("app.core.config.Settings.SKILLS_DIR", str(tmp_path)),
            patch(
                "app.services.ai.skills.policy.get_forbidden_skill_ids",
                AsyncMock(return_value=set()),
            ),
            patch(
                "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
                AsyncMock(),
            ),
        ):
            first = await read_skill_instruction.ainvoke({"skill_id": "auto-skill"})
            assert "技能读取成功" in first
            events = []
            while not queue.empty():
                events.append(queue.get_nowait())

            await read_skill_instruction.ainvoke({"skill_id": "auto-skill"})
            duplicate_events = []
            while not queue.empty():
                duplicate_events.append(queue.get_nowait())

        skill_logs = [
            e for e in events if e.get("type") == "log" and e.get("title", "").startswith("已启用技能:")
        ]
        assert len(skill_logs) == 1
        assert skill_logs[0]["title"] == "已启用技能: 自动选中技能"
        assert skill_logs[0]["id"] == "skill_enabled_auto-skill"
        assert skill_logs[0].get("skill_scope") == "global"
        assert duplicate_events == []
    finally:
        current_user_info.reset(token)
        set_agent_context(None)


@pytest.mark.asyncio
async def test_read_skill_instruction_logs_and_caches_even_when_stats_fail(tmp_path):
    """统计服务异常不能吞掉前端技能提示，也不能让主会话追问缓存断掉。"""
    import asyncio
    from app.core.context import AgentContext, set_agent_context
    from app.services.ai.skills.injector import (
        clear_recent_session_skills_cache,
        get_recent_session_skills,
    )
    from app.services.ai.tools.system_executive_tools import read_skill_instruction
    from app.utils.context import current_user_info

    clear_skill_meta_cache()
    clear_recent_session_skills_cache()
    _write_skill(tmp_path, "stats-fail-skill", name="统计降级技能", description="统计挂了也能提示")
    queue: asyncio.Queue = asyncio.Queue()
    user_info = {"user_id": 9, "user_name": "carol"}
    token = current_user_info.set(user_info)
    set_agent_context(
        AgentContext(
            agent_id="agent-1",
            agent_name="helper",
            conversation_id="conv-child-skill",
            parent_conversation_id="conv-parent-catalog",
            user_id=9,
            event_queue=queue,
        )
    )
    try:
        with (
            patch("app.core.config.Settings.SKILLS_DIR", str(tmp_path)),
            patch(
                "app.services.ai.skills.policy.get_forbidden_skill_ids",
                AsyncMock(return_value=set()),
            ),
            patch(
                "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
                AsyncMock(side_effect=RuntimeError("redis down")),
            ),
        ):
            result = await read_skill_instruction.ainvoke({"skill_id": "stats-fail-skill"})

        assert "技能读取成功" in result
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        assert any(
            e.get("title") == "已启用技能: 统计降级技能" for e in events if e.get("type") == "log"
        )
        # 委派子上下文写 child；主会话下一轮追问读的是 parent，两层都要命中。
        assert get_recent_session_skills(user_info, "conv-child-skill") == ("stats-fail-skill",)
        assert get_recent_session_skills(user_info, "conv-parent-catalog") == ("stats-fail-skill",)
    finally:
        current_user_info.reset(token)
        set_agent_context(None)
        clear_recent_session_skills_cache()


@pytest.mark.asyncio
async def test_attach_skill_catalog_to_config_appends_once(monkeypatch):
    """绕过 AssembleStep 的入口复用它：追加目录、已有目录不重复追加。"""
    block = catalog_module.CATALOG_HEADER + "\n- 子智能体目录（skill_id: sub-skill，personal）"
    builder = AsyncMock(return_value=block)
    monkeypatch.setattr(catalog_module, "build_skill_catalog_block", builder)

    config = SimpleNamespace(
        system_prompt="子智能体自己的 system prompt",
        skills_custom=False,
        skills=[],
    )
    await catalog_module.attach_skill_catalog_to_config(config, {"user_id": 1})
    assert config.system_prompt.startswith("子智能体自己的 system prompt")
    assert block in config.system_prompt

    await catalog_module.attach_skill_catalog_to_config(config, {"user_id": 1})
    assert config.system_prompt.count("[Available Skills Catalog]") == 1
    builder.assert_awaited_once()


@pytest.mark.asyncio
async def test_attach_skill_catalog_to_config_keeps_prompt_when_build_fails(monkeypatch):
    builder = AsyncMock(side_effect=RuntimeError("boom"))
    monkeypatch.setattr(catalog_module, "build_skill_catalog_block", builder)
    config = SimpleNamespace(system_prompt="原 prompt", skills_custom=False, skills=[])

    await catalog_module.attach_skill_catalog_to_config(config, {"user_id": 1})

    assert config.system_prompt == "原 prompt"


@pytest.mark.asyncio
async def test_attach_is_not_fooled_by_skill_usage_text_mentioning_catalog(monkeypatch):
    """平台 skills 使用说明也含 [Available Skills Catalog] 字样，不能据此跳过真目录。"""
    block = catalog_module.CATALOG_HEADER + "\n- 真目录（skill_id: real-skill，global）"
    builder = AsyncMock(return_value=block)
    monkeypatch.setattr(catalog_module, "build_skill_catalog_block", builder)
    config = SimpleNamespace(
        system_prompt="请先看 [Available Skills Catalog] 的说明，再按下面规则执行。\n原 prompt",
        skills_custom=False,
        skills=[],
    )

    await catalog_module.attach_skill_catalog_to_config(config, {"user_id": 1})

    assert block in config.system_prompt
    builder.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("engine_type", ["RAGFLOW", "OPENCLAW", "ragflow"])
async def test_attach_skips_non_local_engines(monkeypatch, engine_type):
    """远端引擎没有平台本地 read_skill_instruction 工具，不应被追加技能目录。"""
    builder = AsyncMock(return_value=catalog_module.CATALOG_HEADER + "\n- x")
    monkeypatch.setattr(catalog_module, "build_skill_catalog_block", builder)
    config = SimpleNamespace(
        system_prompt=f"[Managed by {engine_type}]",
        engine_type=engine_type,
        skills_custom=False,
        skills=[],
    )

    attached = await catalog_module.attach_skill_catalog_to_config(config, {"user_id": 1})

    assert attached is False
    assert config.system_prompt == f"[Managed by {engine_type}]"
    builder.assert_not_awaited()


def test_clone_agent_context_handles_non_dict_engine_config_and_isolates_runtime_meta():
    """engine_config 异常类型不能抛 AttributeError；runtime_model_info/capabilities 应隔离。"""
    from app.core.context import AgentContext, clone_agent_context_for_config

    base = AgentContext(
        agent_id="main",
        agent_name="Main",
        runtime_model_info={"model": "main-model"},
        runtime_tool_capabilities=[{"name": "tool-a"}],
    )
    target = SimpleNamespace(
        agent_id="sub",
        agent_name="Sub",
        engine_config="not-a-dict",
        skills_custom=False,
        skills=[],
    )

    cloned = clone_agent_context_for_config(base, target)
    cloned.runtime_model_info["model"] = "sub-model"
    cloned.runtime_tool_capabilities.append({"name": "tool-b"})

    assert cloned.engine_config == {}
    assert base.runtime_model_info == {"model": "main-model"}
    assert base.runtime_tool_capabilities == [{"name": "tool-a"}]


@pytest.mark.asyncio
async def test_preloaded_full_skill_not_re_recorded_on_subsequent_read(tmp_path):
    """本轮已预载全文的技能再调 read_skill_instruction 时，不重复计激活或重复发启用日志。"""
    import asyncio
    from app.core.config import Settings
    from app.core.context import AgentContext, set_agent_context
    from app.services.ai.skills.injector import SkillInjector
    from app.services.ai.tools.system_executive_tools import read_skill_instruction

    _write_skill(tmp_path, "report-skill", name="周报技能", description="生成周报")
    event_queue: asyncio.Queue = asyncio.Queue()
    ctx = AgentContext(
        agent_id="main",
        agent_name="Main",
        user_id=1,
        conversation_id="conv-dedup",
        event_queue=event_queue,
    )
    set_agent_context(ctx)
    stats_mock = AsyncMock()
    try:
        with (
            patch.object(Settings, "SKILLS_DIR", str(tmp_path)),
            patch(
                "app.services.ai.skills.policy.get_forbidden_skill_ids",
                AsyncMock(return_value=set()),
            ),
            patch(
                "app.services.skill_publication_service.load_user_published_skill_lineage_safe",
                AsyncMock(return_value={"personal_to_platform": {}, "platform_to_personal": {}}),
            ),
            patch.object(
                SkillInjector,
                "resolve_skill_full_load_policy",
                AsyncMock(return_value={"enabled": True, "max_count": 2, "max_bytes": 65536}),
            ),
            patch(
                "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
                stats_mock,
            ),
        ):
            injections = await SkillInjector.inject_skills(
                messages=[{"role": "user", "content": "使用周报技能写周报"}],
                user_query="使用周报技能写周报",
                agent_config=SimpleNamespace(
                    agent_id="main", agent_name="Main", skills_custom=False, skills=[]
                ),
                user_info={"user_id": 1},
                conversation_id="conv-dedup",
            )
            assert len(injections) == 1
            assert stats_mock.await_count == 1
            assert "report-skill" in getattr(ctx, "_recorded_skill_activations", set())

            content = await read_skill_instruction.func("report-skill")
            assert "# Workflow" in content
            assert stats_mock.await_count == 1
            assert event_queue.empty()
    finally:
        set_agent_context(None)


@pytest.mark.asyncio
async def test_summary_injected_skill_read_emits_enabled_log(tmp_path):
    """只注入摘要的技能被 read 后，前端徽标要能从候选升级为已启用。"""
    import asyncio
    from unittest.mock import patch

    from app.core.context import AgentContext, set_agent_context
    from app.services.ai.skills.injector import SkillInjector
    from app.services.ai.tools.system_executive_tools import read_skill_instruction

    _write_skill(tmp_path, "report-skill", name="周报技能", description="生成周报")
    event_queue: asyncio.Queue = asyncio.Queue()
    ctx = AgentContext(
        agent_id="main",
        agent_name="Main",
        user_id=1,
        conversation_id="conv-summary-read",
        event_queue=event_queue,
    )
    set_agent_context(ctx)
    stats_mock = AsyncMock()
    try:
        with (
            patch("app.core.config.Settings.SKILLS_DIR", str(tmp_path)),
            patch(
                "app.services.ai.skills.policy.get_forbidden_skill_ids",
                AsyncMock(return_value=set()),
            ),
            patch(
                "app.services.skill_publication_service.load_user_published_skill_lineage_safe",
                AsyncMock(return_value={"personal_to_platform": {}, "platform_to_personal": {}}),
            ),
            patch.object(
                SkillInjector,
                "resolve_skill_full_load_policy",
                AsyncMock(return_value={"enabled": False, "max_count": 0, "max_bytes": 65536}),
            ),
            patch(
                "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
                stats_mock,
            ),
        ):
            injections = await SkillInjector.inject_skills(
                messages=[{"role": "user", "content": "使用周报技能写周报"}],
                user_query="使用周报技能写周报",
                agent_config=SimpleNamespace(
                    agent_id="main", agent_name="Main", skills_custom=False, skills=[]
                ),
                user_info={"user_id": 1},
                conversation_id="conv-summary-read",
            )
            assert len(injections) == 1
            assert "未预载" in injections[0]
            # 摘要态已记过统计，read 不能再重复记一次。
            assert "report-skill" in getattr(ctx, "_recorded_skill_activations", set())
            assert stats_mock.await_count == 1
            # 但前端还没收到「已启用技能」，读全文后必须补发。
            assert "report-skill" not in getattr(ctx, "_skill_enabled_logged_ids", set())

            content = await read_skill_instruction.func("report-skill")

        assert "技能读取成功" in content
        assert stats_mock.await_count == 1
        events = []
        while not event_queue.empty():
            events.append(event_queue.get_nowait())
        assert any(
            e.get("type") == "log" and e.get("title") == "已启用技能: 周报技能"
            for e in events
        )
    finally:
        set_agent_context(None)
