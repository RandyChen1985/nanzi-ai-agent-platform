"""团队空间在目录列举里的可见性：没授权的空间目录整片不出现在列表里。

覆盖两件事：
- 路由级依赖 `_hydrate_fs_acl` 真的把授权快照灌进了 `user_info`（否则 team 根直接 403）；
- `_list_directory_entries` 按空间过滤（授权了的 finance 出现，没授权的 secret 不出现）。

`db_session` 连的是真实开发库（见 conftest 护栏），所以测试数据全部收敛到
`sp-team-listing-*` / `listing-*` 命名空间，清理一律带 WHERE。
"""
import os

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

# 命名空间：所有行与目录都带这个前缀，绝不碰真实空间数据。
SPACE_ID_GRANTED = "sp-team-listing-fin"
SPACE_ID_HIDDEN = "sp-team-listing-sec"
SLUG_GRANTED = "listing-finance"
SLUG_HIDDEN = "listing-secret"
TEST_SPACE_IDS = (SPACE_ID_GRANTED, SPACE_ID_HIDDEN)
TEST_SLUGS = (SLUG_GRANTED, SLUG_HIDDEN)


async def _user_id_for_key(db_session, api_key) -> int:
    info = await AuthService.verify_api_key(api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    # 认证层下发的字典用 `user_id`；老的 `id` 别名只在部分调用点存在。
    raw = info.get("user_id") or info.get("id")
    return int(raw)


async def _purge(db_session) -> None:
    """清掉本文件造的行（前置 + 收尾各一次），保证重复跑不会撞主键/唯一键。"""
    await db_session.execute(
        delete(FsShareGrant).where(FsShareGrant.space_id.in_(list(TEST_SPACE_IDS)))
    )
    await db_session.execute(
        delete(FsShareSpace).where(FsShareSpace.id.in_(list(TEST_SPACE_IDS)))
    )
    await db_session.commit()


def _purge_dirs() -> None:
    """只删本文件建的空目录；非空或不存在都静默跳过（rmdir 不会递归删）。"""
    team = get_team_root()
    for slug in TEST_SLUGS:
        try:
            os.rmdir(os.path.join(team, slug))
        except OSError:
            pass


@pytest.fixture(autouse=True)
async def _clean_listing_rows(db_session, valid_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _purge(db_session)
    # 快照有 60s Redis 缓存，且本文件会前后来回改授权：必须主动失效，
    # 否则断言读到的是上一个用例（或上一轮运行）的快照。
    await invalidate_acl_snapshot([user_id])
    yield
    await _purge(db_session)
    await invalidate_acl_snapshot([user_id])
    _purge_dirs()


async def _seed(db_session, user_id: int) -> None:
    team = get_team_root()
    os.makedirs(os.path.join(team, SLUG_GRANTED), exist_ok=True)
    os.makedirs(os.path.join(team, SLUG_HIDDEN), exist_ok=True)
    # 所有者刻意写成不存在的用户：本用例只验证「授权」这条路径，不接受所有者特权放行。
    db_session.add(
        FsShareSpace(id=SPACE_ID_GRANTED, slug=SLUG_GRANTED, name="财务共享",
                     owner_user_id=999, status=1)
    )
    db_session.add(
        FsShareSpace(id=SPACE_ID_HIDDEN, slug=SLUG_HIDDEN, name="机密",
                     owner_user_id=999, status=1)
    )
    db_session.add(
        FsShareGrant(space_id=SPACE_ID_GRANTED, rel_path="", target_type="user",
                     target_id=user_id, permission="write")
    )
    await db_session.commit()


async def test_team_root_lists_only_granted_space(db_session, valid_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, user_id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": get_team_root()},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    names = {item["name"] for item in resp.json()["data"]["items"]}
    assert SLUG_GRANTED in names
    assert SLUG_HIDDEN not in names


async def test_list_survives_when_acl_snapshot_loading_fails(db_session, valid_api_key, monkeypatch):
    """迁移没执行（`ai_fs_share_*` 不存在）时，工作空间页不能整页 500。

    团队空间是可选功能；新表没建好不该让「我的目录 / 公共资源」也跟着打不开。
    降级语义是「当作没有任何团队空间」。
    """
    async def _boom(*args, **kwargs):
        raise RuntimeError("Table 'ai_fs_share_spaces' doesn't exist")

    monkeypatch.setattr("app.api.v1.endpoints.fs.hydrate_acl_snapshot", _boom)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "user_root"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    # 团队根不能出现（没有可用空间）
    assert resp.json()["data"]["is_public_dir"] is False
