"""团队空间工具的 ACL 收口：`read_image` 与 `directory_tree_navigator`（C2）。

这两个工具都不走原生文件工具绑定层（`AGENTSCOPE_BUILTIN_TOOL_ALIASES` 之外的
`_WorkspaceFileAccessNativeTool`），改动前：

- `read_image` 只限制「data 根内 + 排除他人工作区」，于是 `<data>/team/<别人slug>/x.png`
  可以直接读；
- `directory_tree_navigator` 只拦 agent_workspaces 与 `/app` 之外的路径，于是整片
  `data/team` 目录树（含未授权空间名与文件大小）可以直接列。

用例在真实 `data/team` 下建 `pytest-team-tools-*` 目录（不查库：快照由测试注入），
结束时按**精确路径**删自己建的文件、再 `rmdir` 自己建的空目录，不做任何递归删除。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.ai.tools import advanced_auxiliary_tools as aux_mod
from app.services.ai.tools.advanced_auxiliary_tools import directory_tree_navigator
from app.services.ai.tools.system_executive_tools import read_image
from app.utils.context import current_user_info
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.no_infrastructure

#: 两个空间目录都带 `pytest-` 前缀，清理只碰这两个精确路径。
GRANTED_SLUG = "pytest-team-tools-granted"
FOREIGN_SLUG = "pytest-team-tools-foreign"

USER_ID = 4242


@pytest.fixture()
def team_dirs() -> Iterator[dict]:
    """建两个空间目录，返回 {slug: 绝对路径, "write": 写文件函数}。"""
    created_files: list[str] = []
    created_dirs: list[str] = []

    def _ensure(relative_dir: str) -> str:
        target = os.path.join(get_team_root(), relative_dir)
        missing: list[str] = []
        cursor = target
        while cursor and not os.path.isdir(cursor):
            missing.append(cursor)
            cursor = os.path.dirname(cursor)
        os.makedirs(target, exist_ok=True)
        created_dirs.extend(reversed(missing))
        return target

    def _write(relative_dir: str, name: str, content: str) -> str:
        directory = _ensure(relative_dir)
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        created_files.append(path)
        return path

    dirs = {
        "granted": _ensure(GRANTED_SLUG),
        "foreign": _ensure(FOREIGN_SLUG),
        "write": _write,
    }
    yield dirs

    for path in created_files:
        try:
            os.remove(path)
        except OSError:
            pass
    for directory in reversed(created_dirs):
        try:
            os.rmdir(directory)
        except OSError:
            # 目录已非空（别人建的 / 同批用例写入）就保留，绝不递归删除
            pass


def _spaces(*, granted_prefixes: dict | None = None) -> dict:
    """快照里的 `spaces` 段：只给 granted 空间授权，foreign 空间永不出现。"""
    return {
        "sp-granted": {
            "slug": GRANTED_SLUG,
            "name": "已授权空间",
            "owner": False,
            "prefixes": granted_prefixes or {"": "read"},
        }
    }


def _user_info(*, granted_prefixes: dict | None = None) -> dict:
    return {
        "user_id": str(USER_ID),
        "id": USER_ID,
        "user_name": "alice",
        "role": "user",
        "fs_acl": {"spaces": _spaces(granted_prefixes=granted_prefixes)},
    }


def _patch_acl_source(monkeypatch, spaces: dict) -> None:
    """把 `prime_acl_snapshot` 换成注入指定快照的假实现（本文件不查库）。"""

    async def _fake_prime(user_info):
        if isinstance(user_info, dict):
            user_info["fs_acl"] = {"spaces": spaces}
            return user_info["fs_acl"]
        return {"spaces": {}}

    monkeypatch.setattr(
        "app.services.fs_share_access.prime_acl_snapshot", _fake_prime
    )


# --------------------------------------------------------------------------- #
# read_image
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_read_image_denied_for_ungranted_team_path(team_dirs):
    path = team_dirs["write"](FOREIGN_SLUG, "secret.png", "not-a-real-png")
    token = current_user_info.set(_user_info())
    try:
        result = await read_image.ainvoke({"path": path})
    finally:
        current_user_info.reset(token)

    # 团队闸门现在收敛在 `validate_safe_path`（同步工具的统一入口），所以拒绝文案是
    # 「安全拦截：无团队空间访问权限」而不是 read_image 自己那句；关键是被拒绝了。
    assert "无团队空间访问权限" in result or "无权访问图片路径" in result
    assert "团队空间" in result


@pytest.mark.asyncio
async def test_read_image_denied_without_identity_context(team_dirs):
    """拿不到身份上下文时团队图片一律拒绝（不能因为「没有他人概念」就放行）。"""
    path = team_dirs["write"](GRANTED_SLUG, "a.png", "not-a-real-png")
    result = await read_image.ainvoke({"path": path})
    assert "无团队空间访问权限" in result or "无权访问图片路径" in result


@pytest.mark.asyncio
async def test_read_image_allowed_with_team_read_grant(team_dirs, monkeypatch):
    """有 read 授权时放行到后续处理（这里让模型解析返回「未配置」，以此证明 ACL 已过）。"""
    path = team_dirs["write"](GRANTED_SLUG, "chart.png", "not-a-real-png")
    monkeypatch.setattr(
        "app.services.ai.multimodal_support.resolve_default_multimodal_model_name",
        AsyncMock(return_value=None),
    )
    token = current_user_info.set(_user_info())
    try:
        result = await read_image.ainvoke({"path": path})
    finally:
        current_user_info.reset(token)

    assert "无权访问图片路径" not in result
    assert "未配置或未启用默认多模态模型" in result


# --------------------------------------------------------------------------- #
# directory_tree_navigator
# --------------------------------------------------------------------------- #


def _ctx(*, is_admin: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        user_id=USER_ID,
        is_admin=is_admin,
        user_dimensions={"user_name": "alice"},
    )


@pytest.mark.asyncio
async def test_directory_tree_denied_for_ungranted_space(team_dirs, monkeypatch):
    team_dirs["write"](FOREIGN_SLUG, "secret.txt", "秘密")
    monkeypatch.setattr(aux_mod, "get_current_agent_context", lambda: _ctx())
    _patch_acl_source(monkeypatch, _spaces())

    result = await directory_tree_navigator.ainvoke({"path": team_dirs["foreign"]})

    assert "安全拦截" in result
    assert "secret.txt" not in result


@pytest.mark.asyncio
async def test_directory_tree_lists_only_granted_subtree(team_dirs, monkeypatch):
    """只授权 `docs` 的成员：能进空间根，但只看到 docs，看不到兄弟目录与根级文件。"""
    team_dirs["write"](os.path.join(GRANTED_SLUG, "docs"), "visible.txt", "可见")
    team_dirs["write"](os.path.join(GRANTED_SLUG, "sibling"), "hidden.txt", "兄弟目录")
    team_dirs["write"](GRANTED_SLUG, "root-only.txt", "根级文件")
    monkeypatch.setattr(aux_mod, "get_current_agent_context", lambda: _ctx())
    _patch_acl_source(monkeypatch, _spaces(granted_prefixes={"docs": "read"}))

    result = await directory_tree_navigator.ainvoke({"path": team_dirs["granted"]})

    assert "visible.txt" in result
    assert "hidden.txt" not in result
    assert "sibling" not in result
    # 根级文件没有被任何前缀覆盖：遍历放行只针对目录层级，文件仍严格判定
    assert "root-only.txt" not in result


@pytest.mark.asyncio
async def test_directory_tree_denied_for_ungranted_parent(team_dirs, monkeypatch):
    """团队根：有任一空间授权才能列，且只列授权空间。"""
    team_dirs["write"](GRANTED_SLUG, "visible.txt", "可见")
    team_dirs["write"](FOREIGN_SLUG, "secret.txt", "秘密")
    monkeypatch.setattr(aux_mod, "get_current_agent_context", lambda: _ctx())
    _patch_acl_source(monkeypatch, _spaces())

    result = await directory_tree_navigator.ainvoke({"path": get_team_root()})

    assert "visible.txt" in result
    assert GRANTED_SLUG in result
    assert FOREIGN_SLUG not in result
    assert "secret.txt" not in result


def test_sync_path_guard_denies_team_path_without_snapshot(monkeypatch):
    """`read_file` / `search_text` 这类同步工具走 validate_safe_path：
    没有团队快照时必须拒绝，不能因为「在 data 根内」就放行。"""
    import pytest

    from app.services.ai.tools import system_executive_tools as tools
    from app.utils.fs_access import get_team_root

    target = f"{get_team_root()}/someone-else/secret.txt"
    monkeypatch.setattr(tools, "_resolve_path_access_user_info", lambda: {"id": 42, "role": "user"})
    with pytest.raises(ValueError):
        tools.validate_safe_path(target)


def test_sync_path_guard_allows_granted_team_path(monkeypatch):
    import os

    from app.services.ai.tools import system_executive_tools as tools
    from app.utils.fs_access import get_team_root

    space_dir = os.path.join(get_team_root(), "pytest-team-sync")
    os.makedirs(space_dir, exist_ok=True)
    target = os.path.join(space_dir, "ok.txt")
    open(target, "w").write("x")
    user = {"id": 42, "role": "user",
            "fs_acl": {"spaces": {"sp-sync": {"slug": "pytest-team-sync", "owner": False,
                                              "prefixes": {"": "read"}}}}}
    monkeypatch.setattr(tools, "_resolve_path_access_user_info", lambda: user)
    try:
        assert tools.validate_safe_path(target) == os.path.realpath(target)
    finally:
        try:
            os.remove(target)
            os.rmdir(space_dir)
        except OSError:
            pass
