"""AI 回复里的团队文件链接必须点得开。

现场问题：Agent 把 PPT 写进团队空间后在回复表格里给出
`share_space/元旦PPT-2027/元旦PPT-2027.html`，聊天渲染器把它变成
`/fs/preview?path=share_space/…`；后端按相对路径只会在本人 docs / 会话目录里找，
找不到就落到「安全越权拦截：无权访问其他用户的私有目录或非授权路径」——
文件明明在团队空间里，右侧面板也打得开，用户只会以为权限坏了。

修复口径：`_resolve_fs_file_path` 在**当前用户授权快照**里按「空间展示名 / slug + 相对路径」
再解析一次；命中不到就照常回落，不改变任何既有解析顺序。
"""
import os
import shutil

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

SLUG = "pytest-team-shortcut"
SPACE_ID = "sp-pytest-team-shortcut"
SPACE_NAME = "share_space"
SUB_DIR = "元旦PPT-2027"
FILE_NAME = "README.md"


def _space_dir() -> str:
    return os.path.join(get_team_root(), SLUG)


@pytest.fixture(autouse=True)
async def _clean(db_session, valid_api_key):
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    uid = int(info.get("user_id") or info.get("id"))
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    await db_session.commit()
    await invalidate_acl_snapshot([uid])
    shutil.rmtree(_space_dir(), ignore_errors=True)
    yield
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    await db_session.commit()
    await invalidate_acl_snapshot([uid])
    shutil.rmtree(_space_dir(), ignore_errors=True)


async def _seed(db_session, valid_api_key, *, permission: str = "write") -> None:
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    uid = int(info.get("user_id") or info.get("id"))
    target_dir = os.path.join(_space_dir(), SUB_DIR)
    os.makedirs(target_dir, exist_ok=True)
    with open(os.path.join(target_dir, FILE_NAME), "w", encoding="utf-8") as handle:
        handle.write("# 团队共享\n")
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name=SPACE_NAME, owner_user_id=uid, status=1)
    )
    db_session.add(
        FsShareGrant(space_id=SPACE_ID, rel_path="", target_type="user",
                     target_id=uid, permission=permission)
    )
    await db_session.commit()
    await invalidate_acl_snapshot([uid])


async def test_preview_accepts_space_name_and_slug_prefix(db_session, valid_api_key):
    """`<空间名>/<相对路径>` 与 `<slug>/<相对路径>` 两种写法都要能打开。"""
    await _seed(db_session, valid_api_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        for label, rel in (
            ("空间展示名", f"{SPACE_NAME}/{SUB_DIR}/{FILE_NAME}"),
            ("磁盘slug", f"{SLUG}/{SUB_DIR}/{FILE_NAME}"),
        ):
            resp = await client.get(
                "/api/v1/chat/fs/preview",
                params={"path": rel, "conversation_id": "conv-shortcut"},
                headers=headers,
            )
            assert resp.status_code == 200, (label, rel, resp.text)
            assert "团队共享" in resp.text


async def test_download_accepts_space_name_prefix(db_session, valid_api_key):
    """下载走同一条解析链，别只修预览。"""
    await _seed(db_session, valid_api_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/download",
            params={"path": f"{SPACE_NAME}/{SUB_DIR}/{FILE_NAME}"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text


async def test_unknown_space_name_still_404(db_session, valid_api_key):
    """快照里没有的空间名不能被解析：既不能打开，也不能借它探测别人的空间。"""
    await _seed(db_session, valid_api_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": f"不存在的空间/{SUB_DIR}/{FILE_NAME}"},
            headers=headers,
        )
        assert resp.status_code in (403, 404), resp.text
        assert "团队共享" not in resp.text

        missing = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": f"{SPACE_NAME}/{SUB_DIR}/nope.md"},
            headers=headers,
        )
        assert missing.status_code == 404, missing.text
