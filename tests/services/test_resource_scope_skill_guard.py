"""资源范围收敛与停用技能净化的 P1 安全回归。"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.resource_scope_normalizer import normalize_resource_scope_for_user
from app.utils.skill_metadata import sanitize_disabled_skill_context

pytestmark = pytest.mark.no_infrastructure


class _EmptyScalars:
    def unique(self):
        return self

    def all(self):
        return []


class _FakeDb:
    async def execute(self, *_args, **_kwargs):
        return SimpleNamespace(scalars=lambda: _EmptyScalars())


def _write_skill(root: Path, skill_id: str) -> Path:
    skill = root / skill_id
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: d\nenabled: true\n---\n\nbody\n",
        encoding="utf-8",
    )
    return skill


def _patch_normalizer_deps(monkeypatch, tmp_path, global_root, personal_root):
    from app.core import config as config_module
    from app.services.ai import skill_resolver
    from app.services.metadata_service import MetadataService
    from app.services.permission_service import PermissionService

    monkeypatch.setattr(
        config_module,
        "settings",
        SimpleNamespace(SKILLS_DIR=str(global_root)),
    )
    monkeypatch.setattr(
        skill_resolver,
        "get_user_personal_skills_dir",
        lambda *_args, **_kwargs: str(personal_root),
    )
    monkeypatch.setattr(
        MetadataService,
        "list_accessible_dataset_options",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        PermissionService,
        "get_knowledge_base_access",
        AsyncMock(return_value={"is_admin": False, "accessible_ids": set()}),
    )


@pytest.mark.asyncio
async def test_resource_scope_drops_global_skills_when_forbidden_lookup_unresolved(monkeypatch, tmp_path):
    from app.services.ai.skills import policy

    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "alpha")
    personal_root.mkdir()
    _patch_normalizer_deps(monkeypatch, tmp_path, global_root, personal_root)
    monkeypatch.setattr(policy, "get_forbidden_skill_ids", AsyncMock(side_effect=RuntimeError("db down")))
    monkeypatch.setattr(
        policy,
        "get_forbidden_skill_ids_with_resolution",
        AsyncMock(return_value=(set(), False)),
        raising=False,
    )

    result = await normalize_resource_scope_for_user(
        _FakeDb(),
        {"user_id": 7, "user_name": "alice", "role": "user"},
        {"skills": [{"id": "alpha", "scope": "global"}]},
    )

    assert result["skills"] == [], "权限查询无法确认时必须 fail-closed，不能保留平台技能"


@pytest.mark.asyncio
async def test_resource_scope_recognizes_public_alias_as_global(monkeypatch, tmp_path):
    from app.services.ai.skills import policy

    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    global_root.mkdir()
    _write_skill(personal_root, "shared")
    _patch_normalizer_deps(monkeypatch, tmp_path, global_root, personal_root)
    monkeypatch.setattr(
        policy,
        "get_forbidden_skill_ids_with_resolution",
        AsyncMock(return_value=(set(), True)),
        raising=False,
    )

    result = await normalize_resource_scope_for_user(
        _FakeDb(),
        {"user_id": 7, "user_name": "alice", "role": "user"},
        {"skills": [{"id": "shared", "scope": "public"}]},
    )

    assert result["skills"] == [], "public 是平台(global)的别名，不能串选同名个人技能"


@pytest.mark.asyncio
async def test_resource_scope_rejects_symlinked_skill_directories(monkeypatch, tmp_path):
    from app.services.ai.skills import policy

    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    global_root.mkdir()
    personal_root.mkdir()
    outside = tmp_path / "outside"
    outside_skill = _write_skill(outside, "leak")
    (global_root / "leak").symlink_to(outside_skill, target_is_directory=True)
    _patch_normalizer_deps(monkeypatch, tmp_path, global_root, personal_root)
    monkeypatch.setattr(
        policy,
        "get_forbidden_skill_ids_with_resolution",
        AsyncMock(return_value=(set(), True)),
        raising=False,
    )

    result = await normalize_resource_scope_for_user(
        _FakeDb(),
        {"user_id": 7, "user_name": "alice", "role": "user"},
        {"skills": [{"id": "leak", "scope": "global"}]},
    )

    assert result["skills"] == []


def test_sanitize_disabled_skill_context_only_clears_disabled_scope_for_same_id():
    personal = {"type": "skill", "url": "shared", "scope": "personal"}
    platform = {"type": "skill", "url": "shared", "scope": "global"}
    messages = [
        {
            "role": "user",
            "content": "用户原话",
            "files": [personal, platform],
        }
    ]

    assert (
        sanitize_disabled_skill_context(
            messages, disabled_scoped_ids={("global", "shared")}
        )
        == 1
    )
    assert messages[0]["files"] == [personal]


def test_sanitize_disabled_skill_context_clears_disabled_personal_attachment():
    personal = {"type": "skill", "url": "shared", "scope": "personal"}
    platform = {"type": "skill", "url": "shared", "scope": "global"}
    messages = [{"role": "user", "content": "用户原话", "files": [platform, personal]}]

    assert (
        sanitize_disabled_skill_context(
            messages, disabled_scoped_ids={("personal", "shared")}
        )
        == 1
    )
    assert messages[0]["files"] == [platform]


def test_sanitize_disabled_skill_context_clears_hint_without_skill_files():
    """历史消息的 files 为空/丢失时，正文里的停用技能预载提示仍必须清洗。"""
    from app.utils.skill_metadata import build_skill_attachment_hint

    hint = build_skill_attachment_hint("disabled", meta_override={"name": "停用技能"})
    messages = [{"role": "user", "content": f"用户问题\n\n---\n\n{hint}"}]

    sanitize_disabled_skill_context(
        messages, disabled_scoped_ids={("global", "disabled")}
    )

    assert "已停用" in messages[0]["content"]
    assert "已随本轮上下文预载" not in messages[0]["content"]


def test_sanitize_disabled_skill_context_preserves_hint_for_kept_personal_same_id():
    """全局技能停用时，若消息只保留了同名启用的个人技能，不能把正文提示误改成已停用。"""
    from app.utils.skill_metadata import build_skill_attachment_hint

    personal = {"type": "skill", "url": "shared", "scope": "personal"}
    hint = build_skill_attachment_hint("shared", meta_override={"name": "我的个人技能"})
    messages = [
        {
            "role": "user",
            "content": f"用户问题\n\n---\n\n{hint}",
            "files": [personal],
        }
    ]

    removed = sanitize_disabled_skill_context(
        messages, disabled_scoped_ids={("global", "shared")}
    )

    assert removed == 0
    assert messages[0]["files"] == [personal]
    assert "已停用" not in messages[0]["content"]
    assert "已随本轮上下文预载" in messages[0]["content"]


def test_sanitize_disabled_skill_context_uses_exact_skill_id_case():
    """平台允许 Foo 与 foo 并存；禁用 Foo 不能把 foo 的附件也清掉。"""
    messages = [
        {
            "role": "user",
            "content": "用户原话",
            "files": [
                {"type": "skill", "url": "shared", "scope": "global"},
            ],
        }
    ]

    assert sanitize_disabled_skill_context(messages, {"SHARED"}) == 0
    assert len(messages[0]["files"]) == 1
