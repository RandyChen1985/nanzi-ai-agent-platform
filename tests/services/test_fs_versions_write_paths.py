"""覆盖写历史副本的**写入口收口**：四条写路径 + `.versions` 一律不可写。

覆盖写会永久丢掉旧内容（回收站只兜「删除」），所以规格 §14.3 要求「覆盖已存在的团队
文件前自动复制一份」。写入口一共四条，任何一条漏掉，承诺就是空话：

| 入口 | 覆盖前备份 | `.versions` 拦截 |
| --- | --- | --- |
| `POST /fs/write`（文本编辑器保存） | ✅ `fs.py` | ✅ `assert_path_writable()` |
| 平台 `write_file` 工具 | ✅ `system_executive_tools.py` | ✅ `is_runtime_path_writable()` |
| Office `word/excel_document_write` | ✅ `document_paths.py` | ✅ 备份抛 `VersionsPathError` |
| 原生 `Write` / `Edit` | ✅ `workspace.py::_maybe_backup_team_file` | ✅ `is_runtime_path_writable()` |

最后一条是模型最常用的写入口，最初一整轮实现里只有它没有备份——本文件钉住它，
以及「upload / create-entry / move / extract 的**管理员分支**也不能往 `.versions` 里塞文件」
（管理员在 data 下全盘可写，那几条分支会跳过 `assert_path_writable`）。
"""
import os

import pytest
from fastapi import HTTPException

from app.utils import fs_access

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture()
def team_file(tmp_path, monkeypatch):
    """一个团队空间里的文本文件（已存在，因此属于「覆盖写」）。"""
    base = tmp_path.resolve()
    data_root = base / "data"
    space = data_root / "team" / "finance"
    (space / ".versions").mkdir(parents=True)
    target = space / "reports" / "纪要.txt"
    target.parent.mkdir(parents=True)
    target.write_text("旧内容", encoding="utf-8")
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(fs_access, "get_user_private_workspace_root", lambda user_info: str(base / "ws"))
    return str(target)


def _owner_user() -> dict:
    return {
        "user_id": "42",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-1": {"slug": "finance", "name": "财务", "owner": True,
                         "prefixes": {"": "write"}},
            }
        },
    }


def _native_write_tool(target: str):
    """只用最小属性构造包装器：本用例验证的是备份分支，不涉及工具映射。"""
    from types import SimpleNamespace

    from app.services.ai.runtime.agentscope.workspace import _WorkspaceFileAccessNativeTool

    return _WorkspaceFileAccessNativeTool(
        SimpleNamespace(name="Write"),
        user_info=_owner_user(),
        workspace_root=str(os.path.dirname(os.path.dirname(target))),
    )


# --------------------------------------------------------------------------- #
# 原生 Write / Edit：覆盖前必须留历史
# --------------------------------------------------------------------------- #


def test_native_write_backs_up_existing_team_file(team_file):
    tool = _native_write_tool(team_file)
    assert tool._maybe_backup_team_file({"file_path": team_file}) is None

    from app.utils.fs_versions import list_file_versions

    versions = list_file_versions(team_file)
    assert len(versions) == 1, versions
    versions_dir = os.path.join(os.path.dirname(os.path.dirname(team_file)), ".versions")
    with open(os.path.join(versions_dir, "reports", versions[0]["version_id"]), encoding="utf-8") as handle:
        assert handle.read() == "旧内容"


def test_native_edit_also_backs_up(team_file):
    from types import SimpleNamespace

    from app.services.ai.runtime.agentscope.workspace import _WorkspaceFileAccessNativeTool
    from app.utils.fs_versions import list_file_versions

    tool = _WorkspaceFileAccessNativeTool(
        SimpleNamespace(name="Edit"),
        user_info=_owner_user(),
        workspace_root=os.path.dirname(os.path.dirname(team_file)),
    )
    assert tool._maybe_backup_team_file({"file_path": team_file}) is None
    assert len(list_file_versions(team_file)) == 1


def test_native_write_to_new_team_file_does_not_create_history(team_file):
    """新建文件没有旧内容可留：不该无脑产出一份空历史。"""
    from app.utils.fs_versions import list_file_versions

    new_file = os.path.join(os.path.dirname(team_file), "新文件.txt")
    tool = _native_write_tool(new_file)
    assert tool._maybe_backup_team_file({"file_path": new_file}) is None
    assert list_file_versions(new_file) == []


def test_native_write_outside_team_space_is_untouched(team_file):
    """私有工作区不出历史副本（本期范围仅团队空间）。"""
    tool = _native_write_tool(team_file)
    assert tool._maybe_backup_team_file({"file_path": "/tmp/普通文件.txt"}) is None


def test_native_write_into_versions_is_refused(team_file):
    """写历史本身必须被拒：允许的话模型「清理目录」就把回滚能力删掉了。"""
    target = os.path.join(os.path.dirname(os.path.dirname(team_file)), ".versions", "x.md")
    tool = _native_write_tool(target)
    message = tool._maybe_backup_team_file({"file_path": target})
    assert message and "写入失败" in message, message
    assert ".versions" in message


def test_native_write_aborts_when_backup_fails(team_file, monkeypatch):
    """备份失败必须放弃写入（fail-closed），不能留下无法回滚的覆盖。"""
    import app.utils.fs_versions as fs_versions

    def _boom(*_args, **_kwargs):
        raise OSError("磁盘已满")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", _boom)
    tool = _native_write_tool(team_file)
    message = tool._maybe_backup_team_file({"file_path": team_file})
    assert message and "放弃" in message, message


@pytest.mark.asyncio
async def test_native_write_backup_cancellation_cleans_new_backup(
    team_file, monkeypatch
):
    """取消发生在备份线程内时，原生 Write 也不能留下无人回收的历史副本。"""
    import asyncio
    import threading

    from app.utils import fs_versions
    from app.utils.fs_versions import list_file_versions

    target = team_file
    before = open(target, encoding="utf-8").read()
    started = threading.Event()
    release = threading.Event()
    real_backup = fs_versions.backup_team_file_before_overwrite

    def slow_backup(*args, **kwargs):
        result = real_backup(*args, **kwargs)
        started.set()
        assert release.wait(2)
        return result

    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", slow_backup
    )
    tool = _native_write_tool(target)

    async def _noop():
        return None

    tool._refresh_forbidden_skill_cache = _noop
    tool._refresh_fs_acl = _noop
    tool._fs_acl_refresh_failed = False

    async def run_write() -> None:
        await tool(file_path=target, content="新内容")

    task = asyncio.create_task(run_write())
    for _ in range(200):
        if started.is_set():
            break
        await asyncio.sleep(0.01)
    assert started.is_set()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert open(target, encoding="utf-8").read() == before
    assert list_file_versions(target) == []


def test_native_write_backup_is_wired_before_tool_call():
    """接线契约：`__call__` 必须在调用原生工具**之前**走备份分支。

    单测只覆盖 `_maybe_backup_team_file` 本身；不钉住调用顺序的话，这段代码可以被
    安全地删掉而所有用例仍然绿（正是最初漏掉它的原因）。
    """
    import inspect

    from app.services.ai.runtime.agentscope.workspace import _WorkspaceFileAccessNativeTool

    source = inspect.getsource(_WorkspaceFileAccessNativeTool.__call__)
    assert "_maybe_backup_team_file" in source
    assert source.index("_maybe_backup_team_file") < source.index("self._native_tool(")


# --------------------------------------------------------------------------- #
# `.versions`：管理员分支也不能写
# --------------------------------------------------------------------------- #


def test_writable_dir_helper_refuses_versions_for_admin(team_file):
    """upload / extract / move 的目标目录解析对管理员也要拦。"""
    from app.api.v1.endpoints.fs import _resolve_writable_dir_path

    versions_dir = os.path.join(os.path.dirname(os.path.dirname(team_file)), ".versions")
    with pytest.raises(HTTPException) as excinfo:
        _resolve_writable_dir_path(versions_dir, {"user_id": "1", "role": "admin"})
    assert excinfo.value.status_code == 403
    assert ".versions" in str(excinfo.value.detail)


def test_writable_entry_helper_refuses_versions_source(team_file):
    """把条目从 `.versions` 里移出去同样要拦（否则等于绕过保留策略搬家）。"""
    from app.api.v1.endpoints.fs import _resolve_writable_entry_path

    version_file = os.path.join(
        os.path.dirname(os.path.dirname(team_file)), ".versions", "reports", "x.txt.20260101-000000"
    )
    with pytest.raises(HTTPException) as excinfo:
        _resolve_writable_entry_path(version_file, _owner_user())
    assert excinfo.value.status_code == 403
    assert ".versions" in str(excinfo.value.detail)


def test_writable_dir_helper_allows_normal_team_dir(team_file):
    """收口不能误伤：正常团队目录仍可写。"""
    from app.api.v1.endpoints.fs import _resolve_writable_dir_path

    reports = os.path.dirname(team_file)
    assert _resolve_writable_dir_path(reports, _owner_user()) == reports
