"""P1：SkillInjector 不得信任外部 ``skillMeta.skill_md_path``。

聊天附件里的 ``skillMeta`` 由客户端提供；只校验"在技能根下"时，可以拿一个合法的
``skill_id`` 指向被禁/停用技能或任意子文件，把其正文塞进 system prompt。
修复要求：不采信外部路径，并且读取器校验文件名（SKILL.md）与父目录归属（= skill_id）。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest

from app.services.ai.skill_resolver import (
    _read_skill_md_if_allowed,
    clear_skill_meta_cache,
    load_skill_md_content,
)

pytestmark = pytest.mark.no_infrastructure


def _write_skill(root: Path, skill_id: str, *, body: str) -> Path:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: {skill_id}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


@pytest.fixture()
def skill_roots(tmp_path, monkeypatch):
    global_root = tmp_path / "global"
    global_root.mkdir()
    _write_skill(global_root, "allowed-skill", body="ALLOWED-BODY-MARKER")
    _write_skill(global_root, "forbidden-skill", body="FORBIDDEN-BODY-MARKER")
    (global_root / "allowed-skill" / "secret.txt").write_text(
        "SECRET-SUBFILE", encoding="utf-8"
    )
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: None,
    )
    clear_skill_meta_cache()
    with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock:
        mock.return_value = str(global_root)
        yield SimpleNamespace(global_root=global_root)
    clear_skill_meta_cache()


def test_load_skill_md_content_rejects_other_skill_path(skill_roots):
    forbidden = skill_roots.global_root / "forbidden-skill" / "SKILL.md"
    assert (
        _read_skill_md_if_allowed(
            str(forbidden),
            allowed_roots=[str(skill_roots.global_root)],
            max_bytes=4096,
            skill_id="allowed-skill",
        )
        is None
    )


def test_load_skill_md_content_rejects_non_skill_md_subfile(skill_roots):
    subfile = skill_roots.global_root / "allowed-skill" / "secret.txt"
    assert (
        _read_skill_md_if_allowed(
            str(subfile),
            allowed_roots=[str(skill_roots.global_root)],
            max_bytes=4096,
            skill_id="allowed-skill",
        )
        is None
    )


def test_load_skill_md_content_never_returns_other_skills_body(skill_roots):
    """公开入口会回退到本 skill 的规范路径，但绝不能返回外部路径指向的别的技能正文。"""
    forbidden = skill_roots.global_root / "forbidden-skill" / "SKILL.md"
    content = load_skill_md_content(
        "allowed-skill", user_info={"id": 1}, skill_md_path=str(forbidden)
    )
    assert content is not None
    assert "ALLOWED-BODY-MARKER" in content
    assert "FORBIDDEN-BODY-MARKER" not in content


@pytest.mark.asyncio
async def test_inject_skills_ignores_external_skill_meta_path(skill_roots):
    from app.services.ai.skills.injector import SkillInjector

    forbidden = skill_roots.global_root / "forbidden-skill" / "SKILL.md"
    messages = [
        {
            "role": "user",
            "content": "",
            "files": [
                {
                    "type": "skill",
                    "url": "allowed-skill",
                    "filename": "allowed-skill (技能)",
                    "size": 0,
                    "ext": "skill",
                    "scope": "global",
                    "skillMeta": {
                        "id": "allowed-skill",
                        "name": "allowed-skill",
                        "description": "allowed",
                        "scope": "global",
                        # 外部可控字段：企图把被禁技能的正文借合法 ID 注入
                        "skill_md_path": str(forbidden),
                    },
                }
            ],
        }
    ]

    with patch(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value={"forbidden-skill"}),
    ), patch.object(
        SkillInjector,
        "resolve_skill_full_load_policy",
        AsyncMock(return_value={"enabled": True, "max_count": 1, "max_bytes": 65536}),
    ), patch(
        "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
        AsyncMock(),
    ):
        injection = await SkillInjector.inject_skills(
            messages=messages,
            user_query="",
            agent_config=SimpleNamespace(agent_id=1),
            user_info={"id": 1},
        )

    joined = "\n".join(injection)
    assert "ALLOWED-BODY-MARKER" in joined, "应仍按合法 skill_id 读到自己的正文"
    assert "FORBIDDEN-BODY-MARKER" not in joined, "不得凭外部 skill_md_path 注入被禁技能"


@pytest.mark.asyncio
async def test_inject_skills_does_not_read_external_path_when_skill_missing(skill_roots):
    """合法 skill_id 其实不存在时，也不能回退去读外部 skillMeta 指向的文件。"""
    from app.services.ai.skills.injector import SkillInjector

    forbidden = skill_roots.global_root / "forbidden-skill" / "SKILL.md"
    messages = [
        {
            "role": "user",
            "content": "",
            "files": [
                {
                    "type": "skill",
                    "url": "ghost-skill",
                    "filename": "ghost (技能)",
                    "size": 0,
                    "ext": "skill",
                    "scope": "global",
                    "skillMeta": {
                        "id": "ghost-skill",
                        "name": "ghost",
                        "description": "",
                        "scope": "global",
                        "skill_md_path": str(forbidden),
                    },
                }
            ],
        }
    ]

    with patch(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value={"forbidden-skill"}),
    ), patch.object(
        SkillInjector,
        "resolve_skill_full_load_policy",
        AsyncMock(return_value={"enabled": True, "max_count": 1, "max_bytes": 65536}),
    ), patch(
        "app.services.ai.skills_stats_service.skills_stats_service.record_activations",
        AsyncMock(),
    ):
        injection = await SkillInjector.inject_skills(
            messages=messages,
            user_query="",
            agent_config=SimpleNamespace(agent_id=1),
            user_info={"id": 1},
        )

    assert "FORBIDDEN-BODY-MARKER" not in "\n".join(injection)
