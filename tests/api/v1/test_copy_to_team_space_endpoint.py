"""`POST /fs/copy-to-team-space` 的端到端链路。

为什么单独一个文件：同目录的 `test_copy_to_team_space.py` 整份标了 `no_infrastructure`，
只做纯函数与源码级断言；而「判权 + 复制」搬进 `fs_team_copy_service` 之后，端点这一层
只剩三件事——ref/path 解析、`run_in_threadpool(service, **kwargs)`、用量缓存失效。
这三件事**一条测试都没覆盖**：kwargs 传参写错会直接 500，而纯函数测试看不出来。

本文件因此用真实 DB 会话 + 真实 `data/team` 目录跑一次完整请求。
"""

import os
import shutil
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.utils.fs_access import get_team_root, get_user_private_workspace_root


def _make_team_space() -> tuple[str, str]:
    slug = f"pytest-team-http-{uuid.uuid4().hex[:6]}"
    root = os.path.join(get_team_root(), slug)
    os.makedirs(os.path.join(root, "inbox"), exist_ok=True)
    return slug, root


@pytest.mark.asyncio
async def test_endpoint_copies_directory_into_team_space(db_session, admin_api_key):
    """整目录复制：目标出现同名目录、内容齐全、源保留。

    用管理员账号：`team_path_permission()` 对 admin 恒为 write，不必先造空间授权。
    """
    slug, space_root = _make_team_space()
    inbox = os.path.join(space_root, "inbox")
    workdir = None
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            me_resp = await client.get("/api/portal/auth/me", headers={"X-API-Key": admin_api_key})
            assert me_resp.status_code == 200, me_resp.text
            user_info = me_resp.json()["data"]

            workspace_root = os.path.normpath(get_user_private_workspace_root(user_info))
            os.makedirs(workspace_root, exist_ok=True)
            folder = f"endpoint-copy-{uuid.uuid4().hex[:8]}"
            workdir = os.path.join(workspace_root, folder)
            os.makedirs(os.path.join(workdir, "src"))
            with open(os.path.join(workdir, "README.md"), "w", encoding="utf-8") as fh:
                fh.write("# 端到端\n")
            with open(os.path.join(workdir, "src", "main.py"), "w", encoding="utf-8") as fh:
                fh.write("print(1)\n")

            resp = await client.post(
                "/api/v1/chat/fs/copy-to-team-space",
                json={"source_path": workdir, "target_dir": inbox},
                headers={"X-API-Key": admin_api_key},
            )
            assert resp.status_code == 200, resp.text
            payload = resp.json()["data"]
            assert payload["is_dir"] is True
            assert payload["copied_files"] == 2

        landed = os.path.join(inbox, folder)
        assert os.path.isfile(os.path.join(landed, "README.md"))
        assert os.path.isfile(os.path.join(landed, "src", "main.py"))
        assert os.path.isdir(workdir), "只复制不移动：源必须保留"
    finally:
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


@pytest.mark.asyncio
async def test_endpoint_rejects_target_outside_team_space(db_session, admin_api_key):
    """目标不在团队空间 → 400（不是 500，也不是静默写到别处）。"""
    from app.utils.fs_paths import get_data_base_dir

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get("/api/portal/auth/me", headers={"X-API-Key": admin_api_key})
        user_info = me_resp.json()["data"]
        workspace_root = os.path.normpath(get_user_private_workspace_root(user_info))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"endpoint-target-{uuid.uuid4().hex[:8]}"
        workdir = os.path.join(workspace_root, folder)
        os.makedirs(workdir)
        try:
            resp = await client.post(
                "/api/v1/chat/fs/copy-to-team-space",
                json={
                    "source_path": workdir,
                    "target_dir": os.path.join(get_data_base_dir(), "agent_workspaces"),
                },
                headers={"X-API-Key": admin_api_key},
            )
            assert resp.status_code == 400, resp.text
            assert "团队空间" in resp.json()["detail"]
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
