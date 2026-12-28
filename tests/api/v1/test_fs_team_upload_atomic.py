"""团队上传的结构锁边界、流式阶段与失败清理。

不经过真实 DB/Redis：直接调用端点函数，只覆盖文件系统与锁逻辑。
"""
import asyncio
import os
import shutil
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException

pytestmark = [pytest.mark.no_infrastructure, pytest.mark.asyncio]


def _user() -> dict:
    return {
        "user_id": "42",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-1": {
                    "slug": "finance",
                    "name": "财务",
                    "owner": True,
                    "prefixes": {"": "write"},
                }
            }
        },
    }


class _ChunkUpload:
    def __init__(self, filename: str, chunks: list[bytes], on_read=None):
        self.filename = filename
        self._chunks = list(chunks)
        self._on_read = on_read

    async def read(self, _size: int = -1) -> bytes:
        if self._on_read is not None:
            callback, self._on_read = self._on_read, None
            callback()
        return self._chunks.pop(0) if self._chunks else b""


@pytest.fixture
def upload_env(tmp_path, monkeypatch):
    from app.utils import fs_access

    base = tmp_path.resolve()
    data_root = base / "data"
    reports = data_root / "team" / "finance" / "reports"
    reports.mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda base=None: str(data_root))
    return data_root, reports


async def _upload(reports, upload, relative_path=None):
    from app.api.v1.endpoints import fs as fs_endpoint

    return await fs_endpoint.upload_to_workspace(
        parent_path=str(reports),
        parent_ref=None,
        relative_path=relative_path,
        file=upload,
        user_info=_user(),
        db=None,
    )


async def test_upload_lock_failure_before_directory_creation_leaves_no_residue(
    upload_env, monkeypatch
):
    from app.utils import team_write_guard

    _data_root, reports = upload_env
    monkeypatch.setattr(
        team_write_guard,
        "team_all_files_write_lock_async",
        lambda: (_ for _ in ()).throw(
            team_write_guard.TeamWriteLockError("lock unavailable")
        ),
    )

    with pytest.raises(HTTPException) as excinfo:
        await _upload(
            reports, _ChunkUpload("a.txt", [b"x"]), relative_path="newdir"
        )

    assert excinfo.value.status_code == 503
    assert not (reports / "newdir").exists()


async def test_upload_streams_outside_structure_lock_and_publishes_atomically(
    upload_env, monkeypatch
):
    from app.api.v1.endpoints import fs as fs_endpoint

    _data_root, reports = upload_env
    real_lock = fs_endpoint._team_entry_locked_async
    state = {"active": 0, "read_active": None}

    @asynccontextmanager
    async def spy(paths, *, is_dir):
        state["active"] += 1
        try:
            async with real_lock(paths, is_dir=is_dir):
                yield
        finally:
            state["active"] -= 1

    def record_read() -> None:
        state["read_active"] = state["active"]

    monkeypatch.setattr(fs_endpoint, "_team_entry_locked_async", spy)
    response = await _upload(
        reports,
        _ChunkUpload("报告.txt", [b"hello", b" world"], on_read=record_read),
        relative_path="sub",
    )

    target = reports / "sub" / "报告.txt"
    assert response.data.path == str(target)
    assert target.read_bytes() == b"hello world"
    assert state["read_active"] == 0, "流式读取阶段不得持有团队结构锁"
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".upload-")]


async def test_upload_target_dir_deleted_during_stream_is_not_resurrected(upload_env):
    _data_root, reports = upload_env
    target_dir = reports / "vanishing"

    def remove_target_dir() -> None:
        shutil.rmtree(target_dir)

    with pytest.raises(HTTPException) as excinfo:
        await _upload(
            reports,
            _ChunkUpload("a.txt", [b"x"], on_read=remove_target_dir),
            relative_path="vanishing",
        )

    assert excinfo.value.status_code == 409
    assert not target_dir.exists(), "目录已删除时不得重建旧路径"


async def test_concurrent_uploads_same_name_publish_without_overwrite(upload_env):
    _data_root, reports = upload_env

    responses = await asyncio.gather(
        _upload(reports, _ChunkUpload("a.txt", [b"one"])),
        _upload(reports, _ChunkUpload("a.txt", [b"two"])),
    )
    names = {response.data.stored_name for response in responses}
    assert len(names) == 2, names
    assert {path.read_bytes() for path in (reports / name for name in names)} == {
        b"one",
        b"two",
    }
