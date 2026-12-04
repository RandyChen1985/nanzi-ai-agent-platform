"""`/fs/versions*` 三个端点的权限与错误语义。

服务层的行为在 `tests/services/test_fs_versions.py` 里逐条钉过；本文件只钉端点这一层
容易写错的两件事：

1. **权限**：列出 / 预览要「能读这个文件」，回滚要「能写」——只读成员能看历史，
   但回滚按钮背后的调用必须 403；
2. **错误码语义**：「版本不存在」是 404，「版本标识非法」是 400，磁盘/写入失败是 500。
   三者混成一个 404 会把真实故障伪装成「历史已被清理」，而这正是用户最容易被误导的地方。

数据落在真实 `data/team` 下（与 `test_fs_team_trash.py` 同一套护栏）：行收敛到
`pytest-team-verapi-*` 命名空间，目录只清理本文件亲手建的精确路径。
"""
import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

SPACE_ID = "sp-pytest-team-verapi"
SLUG = "pytest-team-verapi"
FILE_NAME = "纪要.txt"
REL_DIR = "reports"


def _space_dir() -> str:
    return os.path.join(get_team_root(), SLUG)


def _target() -> str:
    return os.path.join(_space_dir(), REL_DIR, FILE_NAME)


async def _uid(db_session, api_key) -> int:
    info = await AuthService.verify_api_key(api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    return int(info.get("user_id") or info.get("id"))


async def _purge(db_session) -> None:
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    await db_session.commit()


def _purge_dirs() -> None:
    """清掉本文件命名空间下的空间目录（含 `.versions` 里的历史副本）。

    这里用 `rmtree` 而不是逐个 `rmdir`：`.versions/` 下会有多个历史副本文件，
    `rmdir` 失败会让**上一次运行的历史**残留到下一次，断言「只应有 2 份」就会随机飘。
    slug 是 `pytest-team-verapi`（本文件专用命名空间），删它不会碰到任何真实空间。
    """
    import shutil

    shutil.rmtree(_space_dir(), ignore_errors=True)


@pytest.fixture(autouse=True)
async def _clean(db_session, valid_api_key):
    uid = await _uid(db_session, valid_api_key)
    await _purge(db_session)
    await invalidate_acl_snapshot([uid])
    _purge_dirs()
    yield
    await _purge(db_session)
    await invalidate_acl_snapshot([uid])
    _purge_dirs()


async def _seed_for(db_session, uid: int, permission: str) -> None:
    from app.utils.fs_versions import backup_team_file_before_overwrite

    os.makedirs(os.path.dirname(_target()), exist_ok=True)
    with open(_target(), "w", encoding="utf-8") as handle:
        handle.write("第一版")
    backup_team_file_before_overwrite(_target())
    with open(_target(), "w", encoding="utf-8") as handle:
        handle.write("第二版")
    backup_team_file_before_overwrite(_target())
    with open(_target(), "w", encoding="utf-8") as handle:
        handle.write("当前版")

    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name="版本空间", owner_user_id=987654, status=1)
    )
    db_session.add(
        FsShareGrant(
            space_id=SPACE_ID, rel_path=REL_DIR, target_type="user",
            target_id=uid, permission=permission,
        )
    )
    await db_session.commit()
    await invalidate_acl_snapshot([uid])


async def test_list_preview_and_restore_require_matching_permission(
    db_session, valid_api_key
):
    """读成员：能列、能预览、**不能**回滚（回滚是一次覆盖写）。"""
    uid = await _uid(db_session, valid_api_key)
    await _seed_for(db_session, uid, "read")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        listed = await client.get(
            "/api/v1/chat/fs/versions", params={"path": _target()}, headers=headers
        )
        assert listed.status_code == 200, listed.text
        versions = listed.json()["data"]["versions"]
        assert len(versions) == 2, versions
        # 新 → 旧，且只标一份「最新」
        assert [item["is_latest"] for item in versions] == [True, False]

        previewed = await client.get(
            "/api/v1/chat/fs/versions/preview",
            params={"path": _target(), "version_id": versions[0]["version_id"]},
            headers=headers,
        )
        assert previewed.status_code == 200, previewed.text
        assert previewed.json()["data"]["content"] == "第二版"

        denied = await client.post(
            "/api/v1/chat/fs/versions/restore",
            json={"path": _target(), "version_id": versions[0]["version_id"]},
            headers=headers,
        )
        assert denied.status_code == 403, denied.text
        assert "可编辑" in denied.json()["message"]

    # 只读成员的那次回滚不能真的改文件
    with open(_target(), encoding="utf-8") as handle:
        assert handle.read() == "当前版"


async def test_write_member_can_restore(db_session, valid_api_key):
    uid = await _uid(db_session, valid_api_key)
    await _seed_for(db_session, uid, "write")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        listed = await client.get(
            "/api/v1/chat/fs/versions", params={"path": _target()}, headers=headers
        )
        assert listed.status_code == 200, listed.text
        oldest = listed.json()["data"]["versions"][-1]

        restored = await client.post(
            "/api/v1/chat/fs/versions/restore",
            json={"path": _target(), "version_id": oldest["version_id"]},
            headers=headers,
        )
        assert restored.status_code == 200, restored.text
        data = restored.json()["data"]
        # 回滚前的内容被另存成新版本，界面据此承诺「还能退回来」
        assert data["backup_of_previous"], data

    with open(_target(), encoding="utf-8") as handle:
        assert handle.read() == "第一版"


async def test_unknown_version_is_404_but_illegal_id_is_400(db_session, valid_api_key):
    """错误码语义必须区分：404 = 版本没了，400 = 你传的标识不合法。"""
    uid = await _uid(db_session, valid_api_key)
    await _seed_for(db_session, uid, "read")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        missing = await client.get(
            "/api/v1/chat/fs/versions/preview",
            params={"path": _target(), "version_id": f"{FILE_NAME}.19990101-000000"},
            headers=headers,
        )
        assert missing.status_code == 404, missing.text

        illegal = await client.get(
            "/api/v1/chat/fs/versions/preview",
            params={"path": _target(), "version_id": "../evil"},
            headers=headers,
        )
        assert illegal.status_code == 400, illegal.text
        assert "不合法" in illegal.json()["message"]


async def test_non_team_path_is_400(db_session, admin_api_key):
    """私有工作区没有版本机制：明确 400，而不是让前端以为「没历史」是 bug。"""
    from app.utils.fs_paths import get_data_base_dir

    uploads = os.path.join(get_data_base_dir(), "uploads")
    os.makedirs(uploads, exist_ok=True)
    plain = os.path.join(uploads, f"pytest-verapi-plain-{uuid.uuid4().hex[:6]}.txt")
    with open(plain, "w", encoding="utf-8") as handle:
        handle.write("x")
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.get(
                "/api/v1/chat/fs/versions",
                params={"path": plain},
                headers={"X-API-Key": admin_api_key},
            )
        assert resp.status_code == 400, resp.text
        assert "团队空间" in resp.json()["message"]
    finally:
        os.remove(plain)
