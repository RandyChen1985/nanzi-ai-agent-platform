"""契约：目录列表必须能区分「空目录」与「文件夹不显示大小」。

需求来源（用户，对着工作空间根目录的截图）：「如果这个目录是空的，能有个什么标记吗」。

背景：目录的 `size` 恒为 0，所以列表里空目录与非空目录都只显示 `—`，完全同形——
用户只能点进去才发现里面什么都没有。选定方案 A（大小列一枚「空」徽标），
由后端在列表接口下发 `is_empty`，前端只在 `is_empty is True` 时渲染徽标。

这里钉死三件容易写错的事：
1. 三态语义：`True` 空 / `False` 非空 / `None` 读不到。**读不到绝不能报成空**，
   否则「没权限」会被显示成「空的」，比没有标记更误导。
2. 判定口径与列表一致：`.` 开头的条目列表里本来就不展示，只剩 `.gitkeep` / `.DS_Store`
   的目录对用户就是空的；但 `.trash` 是例外——列表会显式追加回收站入口。
3. 文件条目恒为 `None`：只有目录才有「空不空」这回事。
"""

from __future__ import annotations

import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.utils.fs_access import get_user_private_workspace_root
from app.api.v1.endpoints.fs import TRASH_DIR_NAME, _dir_is_empty

# 纯函数级用例不碰数据库/Redis；下面那条走接口的用例需要完整 fixture，不标这个 marker。
UNIT = pytest.mark.no_infrastructure


@UNIT
def test_dir_is_empty_reports_true_and_false(tmp_path):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert _dir_is_empty(str(empty_dir)) is True

    (empty_dir / "readme.md").write_text("x", encoding="utf-8")
    assert _dir_is_empty(str(empty_dir)) is False


@UNIT
def test_hidden_only_directory_counts_as_empty(tmp_path):
    """只剩隐藏文件的目录算空——列表里这些条目本来就不展示。"""
    hidden_only = tmp_path / "hidden-only"
    hidden_only.mkdir()
    (hidden_only / ".gitkeep").write_text("", encoding="utf-8")
    (hidden_only / ".DS_Store").write_text("", encoding="utf-8")
    (hidden_only / ".cache").mkdir()

    assert _dir_is_empty(str(hidden_only)) is True


@UNIT
def test_trash_directory_is_visible_so_not_empty(tmp_path):
    """`.trash` 会被列表显式追加成回收站入口，所以有它的目录不能算空。"""
    with_trash = tmp_path / "with-trash"
    with_trash.mkdir()
    (with_trash / TRASH_DIR_NAME).mkdir()

    assert _dir_is_empty(str(with_trash)) is False


@UNIT
def test_unreadable_directory_returns_none(tmp_path, monkeypatch):
    """读不到必须返回 None：调用方据此「不标空」，而不是标成空。"""
    locked = tmp_path / "locked"
    locked.mkdir()

    def _denied(_path):
        raise PermissionError(13, "Permission denied", str(_path))

    monkeypatch.setattr(os, "scandir", _denied)
    assert _dir_is_empty(str(locked)) is None


@UNIT
def test_missing_directory_returns_none(tmp_path):
    assert _dir_is_empty(str(tmp_path / "not-created-yet")) is None


@pytest.mark.asyncio
async def test_list_payload_marks_empty_and_non_empty_directories(db_session, valid_api_key):
    """列表接口：空目录 True、非空目录 False、文件 None。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get("/api/portal/auth/me", headers={"X-API-Key": valid_api_key})
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        os.makedirs(workspace_root, exist_ok=True)

        # 用唯一名字，避免与系统目录（uploads / skills / sessions…）或并发用例撞名
        token = uuid.uuid4().hex[:8]
        empty_name = f"empty-probe-{token}"
        filled_name = f"filled-probe-{token}"
        empty_dir = os.path.join(workspace_root, empty_name)
        filled_dir = os.path.join(workspace_root, filled_name)
        probe_file_name = f"file-probe-{token}.md"
        probe_file = os.path.join(workspace_root, probe_file_name)

        os.makedirs(empty_dir, exist_ok=True)
        os.makedirs(filled_dir, exist_ok=True)
        with open(os.path.join(filled_dir, "inside.md"), "w", encoding="utf-8") as handle:
            handle.write("x")
        with open(probe_file, "w", encoding="utf-8") as handle:
            handle.write("x")

        try:
            resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": workspace_root},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 200
            items = {item["name"]: item for item in resp.json()["data"]["items"]}

            assert items[empty_name]["is_dir"] is True
            assert items[empty_name]["is_empty"] is True, "空目录必须标出来"

            assert items[filled_name]["is_dir"] is True
            assert items[filled_name]["is_empty"] is False, "有内容的目录不能标空"

            assert items[probe_file_name].get("is_empty") is None, "文件没有「空不空」这回事"
        finally:
            for path in (empty_dir, filled_dir):
                if os.path.isdir(path):
                    for child in os.listdir(path):
                        os.remove(os.path.join(path, child))
                    os.rmdir(path)
            if os.path.isfile(probe_file):
                os.remove(probe_file)
