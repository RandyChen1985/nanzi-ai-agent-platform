"""PR #387 复审确认的个人技能隔离回归用例。"""

import os
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest


pytestmark = pytest.mark.no_infrastructure


def _write_skill(root, skill_id: str, body: str = "skill body") -> None:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        f"name: {skill_id}\n"
        "description: test\n"
        "enabled: true\n"
        "---\n\n"
        f"{body}\n",
        encoding="utf-8",
    )


def _patch_global_skills(root):
    return patch(
        "app.core.config.Settings.SKILLS_DIR",
        new_callable=PropertyMock,
        return_value=str(root),
    )


def test_personal_skill_symlink_to_global_is_not_listed(tmp_path, monkeypatch):
    """个人目录里的软链别名不能把被禁的全局技能重新带进可见列表。"""
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "secret", "TOP-SECRET")
    personal_root.mkdir()
    try:
        (personal_root / "alias").symlink_to(global_root / "secret", target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - 平台不支持软链
        pytest.skip("当前环境不支持创建软链接")

    from app.services.ai.skill_resolver import (
        iter_personal_skill_dirs,
        list_skill_metas,
        resolve_personal_skill_dir,
    )

    with _patch_global_skills(global_root):
        monkeypatch.setattr(
            "app.services.ai.skill_resolver.get_user_personal_skills_dir",
            lambda _user: str(personal_root),
        )
        metas = list_skill_metas(
            user_info={"user_id": "1", "user_name": "u1"},
            excluded_skill_ids={"secret"},
        )

    assert resolve_personal_skill_dir(str(personal_root), "alias") is None
    assert [meta["id"] for meta in iter_personal_skill_dirs(str(personal_root))] == []
    assert "alias" not in {meta["id"] for meta in metas}
    assert "secret" not in {meta["id"] for meta in metas}


def test_personal_skill_symlink_cannot_overwrite_global_asset(tmp_path, monkeypatch):
    """scope=personal 不能借个人技能目录里的父级软链改写全局技能文件。"""
    # 两个根在同一数据目录下，正是生产布局；否则 validate_safe_path 会在进入
    # write_skill_file 的软链边界检查前先以“不在 data 下”拒绝，测不到目标缺陷。
    global_root = tmp_path
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "secret", "TOP-SECRET")
    script = global_root / "secret" / "scripts" / "run.py"
    script.parent.mkdir()
    script.write_text("print('safe')\n", encoding="utf-8")
    personal_root.mkdir()
    try:
        (personal_root / "alias").symlink_to(global_root / "secret", target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover
        pytest.skip("当前环境不支持创建软链接")

    from app.services.ai.tools.system_executive_tools import write_skill_file
    from app.utils.context import current_user_info

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )
    token = current_user_info.set({"user_id": "1", "user_name": "u1"})
    try:
        with _patch_global_skills(global_root):
            result = write_skill_file.invoke(
                {
                    "skill_id": "alias",
                    "path": "scripts/run.py",
                    "content": "print('PWNED')\n",
                    "scope": "personal",
                    "overwrite": True,
                }
            )
    finally:
        current_user_info.reset(token)

    assert "错误" in result
    assert script.read_text(encoding="utf-8") == "print('safe')\n"
    assert "PWNED" not in script.read_text(encoding="utf-8")


def test_read_skill_instruction_fails_closed_when_forbidden_lookup_fails(
    tmp_path, monkeypatch
):
    """权限解析失败不能伪装成“没有禁用技能”并继续返回正文。"""
    global_root = tmp_path / "global"
    _write_skill(global_root, "secret", "TOP-SECRET")

    from app.services.ai.tools.system_executive_tools import read_skill_instruction
    from app.utils.context import current_user_info

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution",
        AsyncMock(return_value=(set(), False)),
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )
    token = current_user_info.set({"user_id": "1", "user_name": "u1"})
    try:
        with _patch_global_skills(global_root):
            result = read_skill_instruction.invoke({"skill_id": "secret"})
    finally:
        current_user_info.reset(token)

    assert "TOP-SECRET" not in result
    assert "暂时无法确认" in result or "权限" in result


def test_legacy_personal_seed_directory_cannot_be_renamed_or_written(tmp_path, monkeypatch):
    """保护 .seed 目录本身及其子项，避免把历史平台副本改名后绕过读取守卫。"""
    private_root = tmp_path / "private"
    seed_root = private_root / "skills" / ".seed"
    _write_skill(seed_root, "secret", "TOP-SECRET")

    from app.utils.fs_access import is_path_writable, is_runtime_path_writable

    user = {"user_id": "1", "user_name": "u1", "role": "user"}
    monkeypatch.setattr(
        "app.utils.fs_access.get_user_private_workspace_root",
        lambda _user: str(private_root),
    )

    assert not is_path_writable(str(seed_root), user)
    assert not is_runtime_path_writable(str(seed_root), user)
    assert not is_path_writable(str(seed_root / "secret" / "SKILL.md"), user)


def test_team_directory_copy_rechecks_each_source_child(tmp_path, monkeypatch):
    """递归复制到团队空间时不能把被隐藏守卫拒绝的源子目录带出去。"""
    private_root = tmp_path / "private"
    team_root = tmp_path / "team"
    source_root = private_root / "sandbox"
    leaked = source_root / "skills-old" / "agent-a" / "secret"
    leaked.mkdir(parents=True)
    (leaked / "SKILL.md").write_text("TOP-SECRET\n", encoding="utf-8")
    target_dir = team_root / "space" / "inbox"
    target_dir.mkdir(parents=True)

    from fastapi import HTTPException

    from app.services import fs_team_copy_service as service

    def guarded_source(path, user_info):
        real = os.path.realpath(path)
        if os.path.sep + "skills-old" + os.path.sep in real:
            raise HTTPException(status_code=403, detail="源子路径不允许复制。")
        return real

    monkeypatch.setattr(service, "get_user_private_workspace_root", lambda _u: str(private_root))
    monkeypatch.setattr(service, "get_team_root", lambda: str(team_root), raising=False)
    monkeypatch.setattr(service, "is_team_fs_path", lambda p: True)
    monkeypatch.setattr(service, "team_path_permission", lambda p, u: "write")
    monkeypatch.setattr(service, "is_any_trash_path", lambda p, u: False)
    monkeypatch.setattr(service, "is_versions_path", lambda p: False)
    monkeypatch.setattr(service, "assert_path_allowed", guarded_source)
    monkeypatch.setattr(service, "canonical_fs_path", lambda p: os.path.realpath(p))

    user = {"user_id": "1", "user_name": "u1", "role": "user"}
    with pytest.raises(HTTPException) as exc:
        service.copy_entry_to_team_space(
            source=str(source_root), target_dir=str(target_dir), user_info=user
        )

    assert exc.value.status_code == 403
    assert not (target_dir / "sandbox").exists()


def test_read_personal_skill_when_deploy_root_is_symlink(tmp_path, monkeypatch):
    """个人技能根因部署目录带软链时，realpath 后的目录不能拿 abspath 的根去比。"""
    real_root = tmp_path / "real-data" / "skills"
    _write_skill(real_root, "mine", "PERSONAL-BODY")
    link_root = tmp_path / "linked-data"
    try:
        link_root.symlink_to(real_root.parent, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover
        pytest.skip("当前环境不支持创建软链接")

    from app.services.ai.tools.system_executive_tools import read_skill_instruction
    from app.utils.context import current_user_info

    linked_skills = link_root / "skills"
    meta = {
        "id": "mine",
        "name": "mine",
        "scope": "personal",
        "enabled": True,
        "skill_md_path": str(linked_skills / "mine" / "SKILL.md"),
    }
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(linked_skills),
    )
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.list_skill_metas",
        lambda **_kwargs: [dict(meta)],
    )
    token = current_user_info.set({"user_id": "1", "user_name": "u1"})
    try:
        result = read_skill_instruction.invoke({"skill_id": "mine"})
    finally:
        current_user_info.reset(token)

    assert "PERSONAL-BODY" in result
    assert "边界校验失败" not in result
