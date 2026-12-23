"""个人技能与同源平台技能的区分、排序优先、血缘折叠与来源透传测试。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest


pytestmark = pytest.mark.no_infrastructure


def _write_skill(root, skill_id: str, name: str, description: str, body: str = "# 步骤\n按流程执行。\n"):
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\nenabled: true\n---\n\n{body}",
        encoding="utf-8",
    )
    return skill_dir


def test_resolve_skills_from_query_prefers_personal_and_folds_global_sibling(tmp_path, monkeypatch):
    from app.services.ai.skill_resolver import clear_skill_meta_cache, resolve_skills_from_query

    clear_skill_meta_cache()
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "public-log-triage-a1b2c3d4", "日志排障助手", "排查网关 502 与上游超时")
    _write_skill(personal_root, "log-triage", "日志排障助手", "排查网关 502 与上游超时（v2 草稿）")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )

    with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock_skills_dir:
        mock_skills_dir.return_value = str(global_root)
        results = resolve_skills_from_query(
            "用一下日志排障助手技能帮我查网关 502",
            user_info={"id": 10, "user_name": "dev"},
        )

    assert len(results) == 1
    assert results[0]["id"] == "log-triage"
    assert results[0]["scope"] == "personal"
    assert results[0].get("folded_sibling_ids") == ["public-log-triage-a1b2c3d4"]


def test_resolve_skills_from_query_respects_explicit_platform_preference(tmp_path, monkeypatch):
    from app.services.ai.skill_resolver import clear_skill_meta_cache, resolve_skills_from_query

    clear_skill_meta_cache()
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "public-log-triage-a1b2c3d4", "日志排障助手", "排查网关 502")
    _write_skill(personal_root, "log-triage", "日志排障助手", "排查网关 502（草稿）")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )

    with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock_skills_dir:
        mock_skills_dir.return_value = str(global_root)
        by_word = resolve_skills_from_query(
            "使用平台版日志排障助手技能排查一下",
            user_info={"id": 10, "user_name": "dev"},
        )
        by_id = resolve_skills_from_query(
            "用 public-log-triage-a1b2c3d4 技能查一下",
            user_info={"id": 10, "user_name": "dev"},
        )
        # 业务词「线上版本 / 平台版本」不应被误判为要求平台版技能
        biz_version_word = resolve_skills_from_query(
            "帮我查一下线上版本和平台版本的 502 日志，用日志排障助手技能",
            user_info={"id": 10, "user_name": "dev"},
        )

    assert len(by_word) == 1
    assert by_word[0]["id"] == "public-log-triage-a1b2c3d4"
    assert by_word[0]["scope"] == "global"
    assert by_word[0].get("folded_sibling_ids") == ["log-triage"]

    assert len(by_id) == 1
    assert by_id[0]["id"] == "public-log-triage-a1b2c3d4"
    assert by_id[0]["scope"] == "global"

    assert len(biz_version_word) == 1
    assert biz_version_word[0]["id"] == "log-triage"
    assert biz_version_word[0]["scope"] == "personal"


@pytest.mark.asyncio
async def test_lineage_folds_renamed_personal_sibling_in_catalog(tmp_path, monkeypatch):
    from app.services.ai.skill_resolver import clear_skill_meta_cache
    from app.services.ai.skills import catalog as catalog_module

    clear_skill_meta_cache()
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "public-log-triage-a1b2c3d4", "日志排障助手", "排查网关 502 与上游超时")
    _write_skill(global_root, "public-sql-audit-9f8e7d6c", "慢查询诊断", "排查数据库慢查询与网关超时联动")
    # 私有版已改名，但通过发布血缘仍与 public-log-triage-a1b2c3d4 同源
    _write_skill(personal_root, "log-triage", "日志排障工作流", "排查网关 502 与上游超时")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )
    monkeypatch.setattr(
        catalog_module, "get_forbidden_skill_ids", AsyncMock(return_value=set())
    )
    lineage = {
        "personal_to_platform": {
            "log-triage": {
                "platform_skill_id": "public-log-triage-a1b2c3d4",
                "publication_version": 1,
                "publication_id": "pub-1",
            }
        },
        "platform_to_personal": {
            "public-log-triage-a1b2c3d4": {
                "source_personal_skill_id": "log-triage",
                "publication_version": 1,
                "publication_id": "pub-1",
            }
        },
    }
    monkeypatch.setattr(
        catalog_module,
        "load_user_published_skill_lineage_safe",
        AsyncMock(return_value=lineage),
    )

    with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock_skills_dir:
        mock_skills_dir.return_value = str(global_root)
        results = await catalog_module.build_skill_catalog_entries(
            user_info={"id": 10, "user_name": "dev"},
            agent_config=SimpleNamespace(
                agent_id="skill-scope-catalog-test", skills_custom=False, skills=[]
            ),
        )

    ids = [item["id"] for item in results]
    assert len(ids) == 2
    # 同源只留个人版；另一条独立平台技能不受影响。
    assert "log-triage" in ids
    assert "public-log-triage-a1b2c3d4" not in ids
    assert "public-sql-audit-9f8e7d6c" in ids


def test_prompt_blocks_and_log_chunk_include_scope_metadata():
    from app.services.ai.agent_prompts import AgentServicePrompts
    from app.services.ai.skills.injector import SkillInjector

    personal_full = AgentServicePrompts.skill_full_instruction_block(
        "日志排障助手",
        "log-triage",
        "排查网关 502",
        "# 步骤",
        scope="personal",
    )
    global_summary = AgentServicePrompts.skill_summary_injection_block(
        "日志排障助手",
        "public-log-triage-a1b2c3d4",
        "排查网关 502",
        scope="global",
    )
    profile = AgentServicePrompts.skills_profile([personal_full, global_summary])
    hint = AgentServicePrompts.skill_discovery_hint()

    assert "个人技能 (personal)" in personal_full
    assert "· 个人技能" in personal_full
    assert "平台技能 (global)" in global_summary
    assert "· 平台技能" in global_summary
    assert "优先按个人技能执行" in profile
    assert "优先选择个人技能" in hint

    enabled_chunk = SkillInjector.build_skill_log_chunk(
        "log-triage",
        "日志排障助手",
        "已从本轮问题匹配个人技能「日志排障助手」(ID: log-triage · scope=personal)。已预载完整 SKILL.md 指令。",
    )
    assert enabled_chunk["skill_scope"] == "personal"

    candidate_chunk = SkillInjector.build_skill_log_chunk(
        "public-log-triage-a1b2c3d4",
        "日志排障助手",
        "已根据本轮问题扫描技能库并匹配平台技能「日志排障助手」(ID: public-log-triage-a1b2c3d4 · scope=global)。已注入摘要；模型须调用 read_skill_instruction 读取 SKILL.md 全文后再执行。",
    )
    assert candidate_chunk["skill_scope"] == "global"
    assert "平台技能" in candidate_chunk["details"]
    assert "scope=global" in candidate_chunk["details"]


@pytest.mark.asyncio
async def test_list_available_skills_annotates_publication_lineage(tmp_path, monkeypatch):
    from app.services.ai.skill_resolver import clear_skill_meta_cache
    from app.services.ai.tools.system_executive_tools import list_available_skills
    from app.utils.context import current_user_info

    clear_skill_meta_cache()
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "public-log-triage-a1b2c3d4", "日志排障助手", "平台版 v1")
    _write_skill(personal_root, "log-triage", "日志排障助手", "个人版 v2 草稿")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )
    lineage = {
        "personal_to_platform": {
            "log-triage": {
                "platform_skill_id": "public-log-triage-a1b2c3d4",
                "publication_version": 1,
                "publication_id": "pub-1",
            }
        },
        "platform_to_personal": {
            "public-log-triage-a1b2c3d4": {
                "source_personal_skill_id": "log-triage",
                "publication_version": 1,
                "publication_id": "pub-1",
            }
        },
    }
    monkeypatch.setattr(
        "app.services.skill_publication_service.load_user_published_skill_lineage_safe",
        AsyncMock(return_value=lineage),
    )

    user_token = current_user_info.set({"id": 10, "user_name": "dev"})
    try:
        with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock_skills_dir:
            mock_skills_dir.return_value = str(global_root)
            raw = await list_available_skills.ainvoke({})
    finally:
        current_user_info.reset(user_token)

    data = json.loads(raw)
    assert data["total"] == 2
    assert data["skills"][0]["id"] == "log-triage"
    assert data["skills"][0]["scope"] == "personal"
    assert data["skills"][0]["published_platform_skill_id"] == "public-log-triage-a1b2c3d4"
    assert data["skills"][0]["published_version"] == 1

    assert data["skills"][1]["id"] == "public-log-triage-a1b2c3d4"
    assert data["skills"][1]["scope"] == "global"
    assert data["skills"][1]["source_personal_skill_id"] == "log-triage"
    assert data["skills"][1]["publication_version"] == 1
    assert "优先选用对应的 scope=personal 版本" in data.get("note", "")


@pytest.mark.asyncio
async def test_get_user_published_skill_lineage_builds_bidirectional_map():
    from app.services.skill_publication_service import get_user_published_skill_lineage

    fake_pub = SimpleNamespace(
        id="pub-uuid-1",
        source_personal_skill_id="log-triage",
        platform_skill_id="public-log-triage-a1b2c3d4",
        current_version=2,
        status="PUBLISHED",
    )

    class _FakeScalars:
        def all(self):
            return [fake_pub]

    class _FakeResult:
        def scalars(self):
            return _FakeScalars()

    fake_session = SimpleNamespace(execute=AsyncMock(return_value=_FakeResult()))
    lineage = await get_user_published_skill_lineage(fake_session, user_id=42)

    assert lineage["personal_to_platform"]["log-triage"]["platform_skill_id"] == "public-log-triage-a1b2c3d4"
    assert lineage["personal_to_platform"]["log-triage"]["publication_version"] == 2
    assert lineage["platform_to_personal"]["public-log-triage-a1b2c3d4"]["source_personal_skill_id"] == "log-triage"


def test_build_skill_log_chunk_does_not_misclassify_skill_named_personal_skill():
    """平台技能的名称若本身包含「个人技能」，不能被误判为 personal。"""
    from app.services.ai.skills.injector import SkillInjector

    chunk = SkillInjector.build_skill_log_chunk(
        "public-personal-skill-helper-12345678",
        "个人技能迁移助手",
        "已从本轮问题匹配平台技能「个人技能迁移助手」(ID: public-personal-skill-helper-12345678 · scope=global)。已预载完整 SKILL.md 指令。",
    )
    assert chunk["skill_scope"] == "global"


@pytest.mark.asyncio
async def test_explicitly_mounted_platform_skill_blocks_mention_from_adding_personal_sibling(tmp_path, monkeypatch):
    """用户手动从平台 Tab 挂载了平台版后，同轮口头提到该技能名，不能再自动把个人版塞进来。"""
    from app.services.ai.skill_resolver import clear_skill_meta_cache
    from app.services.ai.skills.injector import SkillInjector

    clear_skill_meta_cache()
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "public-log-triage-a1b2c3d4", "日志排障助手", "平台版 v1", "# 平台版步骤\n")
    _write_skill(personal_root, "log-triage", "日志排障助手", "个人版 v2 草稿", "# 个人版步骤\n")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=frozenset()),
    )
    monkeypatch.setattr(
        "app.services.skill_publication_service.load_user_published_skill_lineage_safe",
        AsyncMock(
            return_value={
                "personal_to_platform": {
                    "log-triage": {
                        "platform_skill_id": "public-log-triage-a1b2c3d4",
                        "publication_version": 1,
                        "publication_id": "pub-1",
                    }
                },
                "platform_to_personal": {
                    "public-log-triage-a1b2c3d4": {
                        "source_personal_skill_id": "log-triage",
                        "publication_version": 1,
                        "publication_id": "pub-1",
                    }
                },
            }
        ),
    )
    monkeypatch.setattr(
        SkillInjector,
        "resolve_skill_full_load_policy",
        AsyncMock(return_value={"enabled": True, "max_count": 2, "max_bytes": 65536}),
    )
    monkeypatch.setattr(
        "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
        AsyncMock(return_value=None),
    )

    messages = [
        {
            "role": "user",
            "content": "用日志排障助手技能查一下 502",
            "files": [
                {
                    "type": "skill",
                    "url": "public-log-triage-a1b2c3d4",
                    "filename": "日志排障助手 (技能)",
                    "scope": "global",
                    "skillMeta": {
                        "id": "public-log-triage-a1b2c3d4",
                        "name": "日志排障助手",
                        "description": "平台版 v1",
                        "scope": "global",
                    },
                }
            ],
        }
    ]
    with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock_skills_dir:
        mock_skills_dir.return_value = str(global_root)
        injected = await SkillInjector.inject_skills(
            messages=messages,
            user_query="用日志排障助手技能查一下 502",
            agent_config=SimpleNamespace(agent_id="sys-agent-chat", agent_name="assistant", skills_custom=False, skills=[]),
            user_info={"id": 10, "user_name": "dev"},
        )

    assert len(injected) == 1
    assert "public-log-triage-a1b2c3d4" in injected[0]
    assert "平台技能 (global)" in injected[0]
    assert "log-triage`" not in injected[0]
