"""Task 10：AI 原生文件工具对团队空间的权限接线（读放行 / 写按授权）。

覆盖三条契约：

1. 没有团队授权快照时，读 `data/team/<slug>/...` 必须被拒；
2. 有 `read` 前缀授权时，读同一个路径必须放行（`is_runtime_path_allowed` 的团队分支）；
3. 写入按 ACL 放行/拒绝：有 `write` 授权才能写，只读与未授权一律 `PermissionError`。

另有 C1 的越权面回归：Glob/Grep 只校验一次根路径、之后由原生实现整片递归，因此
团队根 / 空间根必须判拒；被授权目录内的 Glob/Grep 必须走逐条校验的 Python 回退，
不能把兄弟空间的文件名与正文带出来。

测试走真实 `data/team` 目录（`get_team_root()`），建的文件在用例结束按精确路径删除，
只清理本次新建的空目录。
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator

import pytest

from app.services.ai.runtime.agentscope import workspace as ws
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

#: 两个空间目录都带 `pytest-` 前缀，用例结束按精确路径删除。
GRANTED_SLUG = "pytest-team-acl-a"
FOREIGN_SLUG = "pytest-team-acl-b"


class _FakeNative:
    name = "Read"

    def __call__(self, **kwargs):
        return {"content": "ok"}


@pytest.fixture
def team_file() -> Iterator:
    """在真实团队根下建一个临时文件，结束时只删自己建的文件/空目录。"""
    created_files: list[str] = []
    created_dirs: list[str] = []

    def _make(relative_path: str, content: str = "x") -> str:
        target = os.path.join(get_team_root(), relative_path)
        parent = os.path.dirname(target)
        missing: list[str] = []
        cursor = parent
        while cursor and not os.path.isdir(cursor):
            missing.append(cursor)
            cursor = os.path.dirname(cursor)
        os.makedirs(parent, exist_ok=True)
        created_dirs.extend(reversed(missing))
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(content)
        created_files.append(target)
        return target

    yield _make

    for target in created_files:
        try:
            os.remove(target)
        except FileNotFoundError:
            pass
        # 覆盖写会在空间根的 `.versions/` 留下历史副本（`fs_versions` 的 fail-closed 备份）。
        # 不清掉的话空间目录永远非空、`rmdir` 必然失败，`data/team/<slug>` 会随每次跑越积
        # 越多。这里**只删本用例这份文件自己的历史**（同目录 + 同名前缀），
        # 绝不整rmtree `.versions`——万一 `<slug>` 是开发库里真实存在的空间，别人的历史还在。
        versions_dir = os.path.join(os.path.dirname(target), ".versions")
        prefix = os.path.basename(target) + "."
        try:
            leftovers = [name for name in os.listdir(versions_dir) if name.startswith(prefix)]
        except OSError:
            leftovers = []
        for name in leftovers:
            try:
                os.remove(os.path.join(versions_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(versions_dir)
        except OSError:
            pass
    for directory in reversed(created_dirs):
        try:
            os.rmdir(directory)
        except OSError:
            # 目录已非空（别人建的 / 并发用例写入）就保留，绝不递归删除。
            pass


def _user_with(spaces: dict) -> dict:
    return {"id": 42, "role": "user", "fs_acl": {"spaces": spaces}}


async def test_read_denied_without_team_grant(team_file, tmp_path):
    target = team_file(os.path.join("finance", "a.txt"))

    tool = ws._WorkspaceFileAccessNativeTool(
        _FakeNative(),
        user_info=_user_with({}),
        workspace_root=str(tmp_path),
    )
    with pytest.raises(PermissionError):
        await tool(file_path=target)


async def test_read_allowed_with_team_read_grant(team_file, tmp_path):
    target = team_file(os.path.join("finance", "a.txt"))

    user = _user_with(
        {"sp-1": {"slug": "finance", "owner": False, "prefixes": {"": "read"}}}
    )
    tool = ws._WorkspaceFileAccessNativeTool(
        _FakeNative(), user_info=user, workspace_root=str(tmp_path)
    )
    assert await tool(file_path=target) is not None


async def test_write_to_team_space_requires_write_grant(team_file, tmp_path):
    """开放团队写入后，判定仍然严格：**只有 write 授权覆盖才放行**。

    两条都要钉住——只测「有权限能写」会漏掉越权，只测「没权限被拒」会让人以为功能没开。
    """
    class _WriteNative(_FakeNative):
        name = "Write"

    target = team_file(os.path.join("finance", "b.txt"))

    read_only = _user_with(
        {"sp-1": {"slug": "finance", "owner": False, "prefixes": {"": "read"}}}
    )
    with pytest.raises(PermissionError):
        await ws._WorkspaceFileAccessNativeTool(
            _WriteNative(), user_info=read_only, workspace_root=str(tmp_path)
        )(file_path=target, content="x")

    ungranted = _user_with(
        {"sp-1": {"slug": "finance", "owner": False, "prefixes": {"other": "write"}}}
    )
    with pytest.raises(PermissionError):
        await ws._WorkspaceFileAccessNativeTool(
            _WriteNative(), user_info=ungranted, workspace_root=str(tmp_path)
        )(file_path=target, content="x")

    writer = _user_with(
        {"sp-1": {"slug": "finance", "owner": False, "prefixes": {"": "write"}}}
    )
    # 有写授权：不再被 ACL 拒绝（真实落盘由原生工具完成，这里只验证闸门放行）
    await ws._WorkspaceFileAccessNativeTool(
        _WriteNative(), user_info=writer, workspace_root=str(tmp_path)
    )(file_path=target, content="x")


# --------------------------------------------------------------------------- #
# C1：Glob/Grep 不得让原生工具整片递归团队目录
# --------------------------------------------------------------------------- #

GRANTED_MARKER = "acl-granted-marker"
FOREIGN_MARKER = "acl-foreign-marker"


class _NoNativeGlob:
    """原生 Glob 一旦被调用就失败：团队路径必须走 Python 回退。"""

    name = "Glob"

    def __call__(self, **kwargs):  # pragma: no cover - 触发即说明回退没生效
        raise AssertionError(f"团队路径不应落到原生 Glob: {kwargs}")


class _NoNativeGrep:
    name = "Grep"

    def __call__(self, **kwargs):  # pragma: no cover - 触发即说明回退没生效
        raise AssertionError(f"团队路径不应落到原生 Grep: {kwargs}")


def _user_granted(prefixes: dict, *, slug: str = GRANTED_SLUG) -> dict:
    return _user_with({"sp-a": {"slug": slug, "owner": False, "prefixes": prefixes}})


async def test_glob_on_team_root_is_denied(team_file, tmp_path):
    """从团队根 Glob：必须失败，连未授权空间的名字都拿不到。"""
    team_file(os.path.join(FOREIGN_SLUG, "secret.txt"), FOREIGN_MARKER)
    tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGlob(),
        user_info=_user_granted({"": "read"}, slug=GRANTED_SLUG),
        workspace_root=str(tmp_path),
    )
    with pytest.raises(PermissionError):
        await tool(pattern="**/*", path=get_team_root())


async def test_grep_on_team_root_is_denied(team_file, tmp_path):
    team_file(os.path.join(FOREIGN_SLUG, "secret.txt"), FOREIGN_MARKER)
    tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGrep(),
        user_info=_user_granted({"": "read"}, slug=GRANTED_SLUG),
        workspace_root=str(tmp_path),
    )
    with pytest.raises(PermissionError):
        await tool(pattern=FOREIGN_MARKER, path=get_team_root())


async def test_glob_on_ungranted_space_is_denied(team_file, tmp_path):
    """有 A 空间授权、无 B 空间授权：对 B 的 Glob 必须失败。"""
    foreign_dir = os.path.join(get_team_root(), FOREIGN_SLUG)
    team_file(os.path.join(FOREIGN_SLUG, "secret.txt"), FOREIGN_MARKER)
    tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGlob(),
        user_info=_user_granted({"": "read"}, slug=GRANTED_SLUG),
        workspace_root=str(tmp_path),
    )
    with pytest.raises(PermissionError):
        await tool(pattern="**/*.txt", path=foreign_dir)


async def test_glob_in_granted_space_lists_only_its_own_files(team_file, tmp_path):
    """被授权目录内 Glob：走 Python 回退，结果里不能出现另一个空间的文件名。"""
    granted_dir = os.path.join(get_team_root(), GRANTED_SLUG)
    own = team_file(os.path.join(GRANTED_SLUG, "own.txt"), GRANTED_MARKER)
    team_file(os.path.join(FOREIGN_SLUG, "secret.txt"), FOREIGN_MARKER)

    tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGlob(),
        user_info=_user_granted({"": "read"}, slug=GRANTED_SLUG),
        workspace_root=str(tmp_path),
    )
    result = await tool(pattern="**/*.txt", path=granted_dir)
    text = ws._tool_result_text(result)

    assert own in text
    assert FOREIGN_SLUG not in text
    assert "secret.txt" not in text


async def test_grep_in_granted_space_does_not_leak_foreign_content(team_file, tmp_path):
    """两个空间都有同一标记时，Grep 只能命中被授权空间里的那一份。"""
    granted_dir = os.path.join(get_team_root(), GRANTED_SLUG)
    own = team_file(os.path.join(GRANTED_SLUG, "own.txt"), "shared-marker own")
    foreign = team_file(os.path.join(FOREIGN_SLUG, "secret.txt"), "shared-marker foreign")

    tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGrep(),
        user_info=_user_granted({"": "read"}, slug=GRANTED_SLUG),
        workspace_root=str(tmp_path),
    )
    result = await tool(pattern="shared-marker", path=granted_dir)
    text = ws._tool_result_text(result)

    assert own in text
    assert foreign not in text
    assert "foreign" not in text


async def test_grep_on_ungranted_space_is_denied(team_file, tmp_path):
    foreign_dir = os.path.join(get_team_root(), FOREIGN_SLUG)
    team_file(os.path.join(FOREIGN_SLUG, "secret.txt"), FOREIGN_MARKER)
    tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGrep(),
        user_info=_user_granted({"": "read"}, slug=GRANTED_SLUG),
        workspace_root=str(tmp_path),
    )
    with pytest.raises(PermissionError):
        await tool(pattern=FOREIGN_MARKER, path=foreign_dir)


# --------------------------------------------------------------------------- #
# Minor 7：fs_acl 快照按「时间戳 + TTL」刷新，不能只看「有没有快照」
# --------------------------------------------------------------------------- #


async def test_fs_acl_refresh_throttled_by_ttl(tmp_path, monkeypatch):
    calls: list[int] = []

    async def _fake_prime(user_info):
        calls.append(1)
        if isinstance(user_info, dict):
            user_info["fs_acl"] = {"spaces": {}}
        return {"spaces": {}}

    monkeypatch.setattr("app.services.fs_share_access.prime_acl_snapshot", _fake_prime)

    # 1) 构造时已带快照：按「刚刷新」起算，TTL 内不回源
    tool = ws._WorkspaceFileAccessNativeTool(
        _FakeNative(), user_info=_user_with({}), workspace_root=str(tmp_path)
    )
    await tool._refresh_fs_acl()
    assert calls == [], "TTL 内不应每轮工具调用都回源"

    # 2) 时间戳过期：必须回源（长会话里撤权才能收敛）
    tool._fs_acl_refreshed_at -= ws.FS_ACL_REFRESH_TTL_SECONDS + 1
    await tool._refresh_fs_acl()
    assert len(calls) == 1

    # 3) 刚刷新过：又回到 TTL 内，不再回源
    await tool._refresh_fs_acl()
    assert len(calls) == 1

    # 4) 没有快照的新 wrapper：首次调用一定回源
    tool_without_snapshot = ws._WorkspaceFileAccessNativeTool(
        _FakeNative(),
        user_info={"id": 42, "role": "user"},
        workspace_root=str(tmp_path),
    )
    await tool_without_snapshot._refresh_fs_acl()
    assert len(calls) == 2


async def test_subdirectory_member_glob_and_grep_from_space_root(team_file, tmp_path):
    """子目录授权成员在团队空间根调用 Glob/Grep 必须命中授权子树，且不泄露根文件与兄弟目录。"""
    space_dir = os.path.join(get_team_root(), GRANTED_SLUG)
    allowed_file = team_file(os.path.join(GRANTED_SLUG, "a", "b", "docs", "ok.txt"), "TOKEN-SUB-123")
    root_file = team_file(os.path.join(GRANTED_SLUG, "root-secret.txt"), "TOKEN-SUB-123")
    sibling_file = team_file(os.path.join(GRANTED_SLUG, "sibling", "sib-secret.txt"), "TOKEN-SUB-123")

    member = _user_granted({"a/b/docs": "read"}, slug=GRANTED_SLUG)

    glob_tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGlob(), user_info=member, workspace_root=str(tmp_path)
    )
    glob_text = ws._tool_result_text(await glob_tool(pattern="**/*.txt", path=space_dir))
    assert allowed_file in glob_text
    assert root_file not in glob_text
    assert sibling_file not in glob_text

    grep_tool = ws._WorkspaceFileAccessNativeTool(
        _NoNativeGrep(), user_info=member, workspace_root=str(tmp_path)
    )
    grep_text = ws._tool_result_text(await grep_tool(pattern="TOKEN-SUB-123", path=space_dir))
    assert allowed_file in grep_text
    assert root_file not in grep_text
    assert sibling_file not in grep_text
