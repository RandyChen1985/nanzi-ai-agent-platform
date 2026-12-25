"""禁用公共技能：策略集合与各拦截点的过滤语义。

复用 ``ResourcePermission(resource_type="forbidden_skill")``，与 forbidden_tool 平行，无需迁移。

语义（产品已确认）：禁的是"平台发布的那一份"。用户自建的同名个人技能不受影响——运行时
本来就是个人覆盖公共，所以过滤必须发生在**合并之前**、且只作用于 global 技能。
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest

from app.services.ai.runtime.agentscope.workspace import discover_platform_skill_paths
from app.services.ai.skill_resolver import (
    list_skill_metas,
    resolve_skills_from_query,
)


pytestmark = pytest.mark.no_infrastructure


def _write_skill(root: Path, skill_id: str, *, enabled: bool = True, name: str | None = None) -> None:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    display = name or skill_id
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {display}\ndescription: 演示 {skill_id} 的能力\n"
        f"enabled: {str(enabled).lower()}\n---\n\n# {display}\n",
        encoding="utf-8",
    )


@pytest.fixture()
def skills_env(tmp_path, monkeypatch):
    """平台目录：alpha（用户列表查询）、beta、gamma（已禁用）；个人目录：与公共同名的 alpha。"""
    global_root = tmp_path / "global"
    personal_root = tmp_path / "personal"
    _write_skill(global_root, "alpha", name="用户列表查询")
    _write_skill(global_root, "beta")
    _write_skill(global_root, "gamma", enabled=False)
    _write_skill(personal_root, "alpha", name="用户列表查询")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )

    with patch("app.core.config.Settings.SKILLS_DIR", new_callable=PropertyMock) as mock_dir:
        mock_dir.return_value = str(global_root)
        yield SimpleNamespace(global_root=global_root, personal_root=personal_root)


def test_forbidden_global_skill_disappears_when_nothing_overrides_it(skills_env):
    metas = list_skill_metas(user_info={"id": 1}, excluded_skill_ids={"beta"})

    assert "beta" not in {meta["id"] for meta in metas}
    # 未被禁的技能照旧
    assert "alpha" in {meta["id"] for meta in metas}


def test_forbidden_global_skill_falls_back_to_the_users_own_same_named_skill(skills_env):
    """禁的是平台那一份；用户自己的同名技能仍可用（个人覆盖公共）。"""
    metas = list_skill_metas(user_info={"id": 1}, excluded_skill_ids={"alpha"})
    by_id = {meta["id"]: meta for meta in metas}

    assert "alpha" in by_id
    assert by_id["alpha"]["scope"] == "personal"


def test_mention_path_cannot_reach_a_forbidden_skill(skills_env):
    """口头点名走 list_skill_metas，禁用后应拿不到该技能。"""
    mention_query = "使用 beta 技能"

    # 对照：不禁时能命中，证明下面的"拿不到"不是因为查询本身无效
    assert any(
        meta["id"] == "beta"
        for meta in resolve_skills_from_query(mention_query, user_info={"id": 1})
    )

    assert not any(
        meta["id"] == "beta"
        for meta in resolve_skills_from_query(
            mention_query, user_info={"id": 1}, excluded_skill_ids={"beta"}
        )
    )


def test_workspace_materialization_skips_forbidden_global_skills(skills_env):
    paths = discover_platform_skill_paths(
        user_info={"id": 1},
        forbidden_skill_ids={"alpha", "beta"},
    )

    assert {os.path.basename(path) for path in paths} == {"alpha"}
    assert str(skills_env.personal_root) in paths[0]


def test_dropping_forbidden_skills_keeps_non_skill_attachments():
    """显式挂载过滤：被禁技能不注入，其他类型附件不受影响。"""
    from app.services.ai.skills.policy import drop_forbidden_skill_items

    items = [
        {"type": "skill", "url": "alpha"},
        {"type": "skill", "url": "beta"},
        {"type": "file", "url": "beta"},
    ]

    assert drop_forbidden_skill_items(items, {"beta"}) == [
        {"type": "skill", "url": "alpha"},
        {"type": "file", "url": "beta"},
    ]
    # 没有禁用项时原样返回，且不修改入参
    assert drop_forbidden_skill_items(items, set()) == items


class _FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _permission_patch(forbidden_skills, *, roles=None):
    perms = SimpleNamespace(
        roles=set(roles or {"user"}),
        permissions=SimpleNamespace(forbidden_skills=list(forbidden_skills)),
    )
    service = AsyncMock()
    service.get_user_permissions = AsyncMock(return_value=perms)
    return patch("app.services.permission_service.PermissionService", return_value=service)


@pytest.mark.asyncio
async def test_policy_ids_come_from_user_permissions():
    from app.services.ai.skills.policy import get_forbidden_skill_ids

    with patch("app.core.orm.AsyncSessionLocal", return_value=_FakeSession()), _permission_patch(
        ["docx", "pdf"]
    ):
        assert await get_forbidden_skill_ids(1) == {"docx", "pdf"}


@pytest.mark.asyncio
async def test_policy_is_disabled_for_admins():
    from app.services.ai.skills.policy import get_forbidden_skill_ids

    with patch("app.core.orm.AsyncSessionLocal", return_value=_FakeSession()), _permission_patch(
        ["docx"], roles={"admin"}
    ):
        assert await get_forbidden_skill_ids(1) == set()


@pytest.mark.asyncio
async def test_policy_failure_degrades_instead_of_raising():
    """策略不可用时不抛异常：与 list_skill_metas 的降级风格一致（返回空集合）。"""
    from app.services.ai.skills.policy import get_forbidden_skill_ids

    with patch("app.core.orm.AsyncSessionLocal", side_effect=RuntimeError("db down")):
        assert await get_forbidden_skill_ids(1) == set()


@pytest.mark.asyncio
async def test_skill_tools_hide_and_reject_forbidden_skills(skills_env, monkeypatch):
    """工具侧：清单不列被禁技能，直接读取被禁技能被拒绝。"""
    from app.services.ai.tools import system_executive_tools
    from app.utils.context import current_user_info

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value={"beta"}),
    )
    token = current_user_info.set({"id": 1, "u_id_val": 1})
    try:
        listing = await system_executive_tools.list_available_skills.func()
        assert '"beta"' not in listing
        assert '"alpha"' in listing

        rejected = await system_executive_tools.read_skill_instruction.func("beta")
        assert "被权限规则禁用" in rejected
    finally:
        current_user_info.reset(token)


def test_injector_wires_forbidden_skills_into_every_injection_path():
    """注入器每条路（挂载 / 点名）都必须带上禁用集合。

    只做源码级契约：过滤本身落在 list_skill_metas / drop_forbidden_skill_items，行为由上面的
    用例覆盖；这里守住接线——首版实现只改了挂载，把点名给漏掉了。
    自动扫描已退出主路径（改由常驻目录的 build_skill_catalog_entries 走同一份
    list_skill_metas + forbidden 过滤），所以这里只剩点名一处 skill_filter。
    注：原先还有第四条「新会话首轮门禁」，该门禁已整体移除（它对所有智能体无条件预载
    using-superpowers，见 tests/services/test_forbidden_policy_consistency.py 第 9 节）。
    """
    source = Path("app/services/ai/skills/injector.py").read_text(encoding="utf-8")

    # 点名一处 skill_filter 定义要补上禁用集合（扫描那条路已删除）
    assert source.count('skill_filter["excluded_skill_ids"] =') == 1
    # 挂载路径不走 skill_filter，单独过滤
    assert "drop_forbidden_skill_items(" in source


def test_forbidden_skill_ids_are_case_insensitive(skills_env):
    """权限表里遗留大写 ID 也不能绕过过滤：解析、发现、显式挂载同一口径。"""
    from app.services.ai.skills.policy import drop_forbidden_skill_items

    assert not any(
        meta["id"] == "beta"
        for meta in list_skill_metas(user_info={"id": 1}, excluded_skill_ids={"BETA"})
    )
    paths = discover_platform_skill_paths(
        user_info={"id": 1}, forbidden_skill_ids={"ALPHA", "BETA"}
    )
    assert {os.path.basename(path) for path in paths} == {"alpha"}  # 仅剩个人 alpha
    items = [{"type": "skill", "url": "BETA"}, {"type": "skill", "url": "alpha"}]
    assert drop_forbidden_skill_items(items, {"BETA"}) == [items[1]]
