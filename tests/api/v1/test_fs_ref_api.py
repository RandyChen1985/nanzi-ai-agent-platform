"""资源化地址 ref 的接口行为（规格 §13.4 / §13.5）。

钉住四件事：

1. `?ref=mine` 与 `?path=<本人私有根>` 落到同一个目录（ref 只是寻址，不是另一套语义）；
2. **ref 不是权限**：解析成功不代表放行——别人的团队空间仍 403，`user/<user_key>` 仍 403；
3. 非法语法 400、空间不存在或无权限统一 403（`..` 不做归一化）；
4. 响应侧 `current_ref` / `parent_ref` / `items[].ref` 都有值，且**不含绝对路径 / slug**。

连真实开发库与真实 `data/team`：空间行、目录、文件全部收在 `pytest-team-ref-*`
命名空间；清理一律带 WHERE，目录只 rmdir 自己建的精确路径。
"""

import base64
import os

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root, get_user_private_workspace_root
from app.utils.fs_paths import get_data_base_dir

pytestmark = pytest.mark.asyncio

LIST_URL = "/api/v1/chat/fs/list"
PREVIEW_URL = "/api/v1/chat/fs/preview"
DOWNLOAD_URL = "/api/v1/chat/fs/download"
BATCH_DOWNLOAD_URL = "/api/v1/chat/fs/batch-download"

# 命名空间：主键 / slug / 目录名都带前缀，绝不碰真实空间数据。
SPACE_ID = "sp-pytest-team-ref-other"
SLUG = "pytest-team-ref-other"
MISSING_SPACE = "sp-pytest-team-ref-missing"
MINE_SUBDIR = "pytest-team-ref-mine"
MINE_FILE = "note.md"
TEST_SPACE_IDS = (SPACE_ID,)
TEST_SLUGS = (SLUG,)


async def _user_info(db_session, api_key) -> dict:
    info = await AuthService.verify_api_key(api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    return info


async def _purge_rows(db_session) -> None:
    await db_session.execute(
        delete(FsShareGrant).where(FsShareGrant.space_id.in_(list(TEST_SPACE_IDS)))
    )
    await db_session.execute(
        delete(FsShareSpace).where(FsShareSpace.id.in_(list(TEST_SPACE_IDS)))
    )
    await db_session.commit()


def _purge_dirs(private_root: str) -> None:
    """只删本文件建的精确路径；非空或不存在都静默跳过（rmdir 不递归）。"""
    for file_path in (
        os.path.join(private_root, MINE_SUBDIR, MINE_FILE),
        os.path.join(get_team_root(), SLUG, "财务", "secret.txt"),
    ):
        try:
            os.remove(file_path)
        except OSError:
            pass
    for dir_path in (
        os.path.join(private_root, MINE_SUBDIR),
        os.path.join(get_team_root(), SLUG, "财务"),
        os.path.join(get_team_root(), SLUG),
    ):
        try:
            os.rmdir(dir_path)
        except OSError:
            pass


@pytest.fixture()
async def ref_env(seed_data, db_session, valid_api_key):
    """私有一层子目录 + 一个「别人的、没有授权给我的」团队空间。"""
    info = await _user_info(db_session, valid_api_key)
    user_id = int(info["user_id"])
    private_root = get_user_private_workspace_root(info)
    assert private_root
    os.makedirs(private_root, exist_ok=True)
    mine_dir = os.path.join(private_root, MINE_SUBDIR)
    os.makedirs(mine_dir, exist_ok=True)
    with open(os.path.join(mine_dir, MINE_FILE), "w", encoding="utf-8") as handle:
        handle.write("hello ref")

    await _purge_rows(db_session)
    # 所有者刻意写成不存在的用户，且**不建任何 grant**：本文件要验证的是「解析成功但 ACL 拒绝」。
    team_dir = os.path.join(get_team_root(), SLUG)
    os.makedirs(os.path.join(team_dir, "财务"), exist_ok=True)
    with open(os.path.join(team_dir, "财务", "secret.txt"), "w", encoding="utf-8") as handle:
        handle.write("secret")
    db_session.add(
        FsShareSpace(
            id=SPACE_ID, slug=SLUG, name="别人的空间", owner_user_id=999, status=1
        )
    )
    await db_session.commit()
    # 快照有 60s Redis 缓存：本轮新增/删除空间后必须主动失效，否则断言读到上一轮快照。
    await invalidate_acl_snapshot([user_id])

    env = {
        "user_id": user_id,
        "user_info": info,
        "private_root": private_root,
        "mine_dir": mine_dir,
        "mine_file": os.path.join(mine_dir, MINE_FILE),
        "team_dir": team_dir,
    }
    try:
        yield env
    finally:
        await _purge_rows(db_session)
        await invalidate_acl_snapshot([user_id])
        _purge_dirs(private_root)


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_ref_mine_and_path_private_root_return_same_directory(ref_env, valid_api_key):
    headers = {"X-API-Key": valid_api_key}
    async with _client() as client:
        by_ref = await client.get(LIST_URL, params={"ref": "mine"}, headers=headers)
        by_path = await client.get(
            LIST_URL, params={"path": ref_env["private_root"]}, headers=headers
        )

    assert by_ref.status_code == 200, by_ref.text
    assert by_path.status_code == 200, by_path.text
    ref_data = by_ref.json()["data"]
    path_data = by_path.json()["data"]
    assert ref_data["current_path"] == path_data["current_path"]
    assert {item["path"] for item in ref_data["items"]} == {
        item["path"] for item in path_data["items"]
    }
    assert ref_data["current_ref"] == "mine"
    assert ref_data["parent_ref"] is None, "本人私有根就是可浏览的根，没有上级 ref"


async def test_ref_listing_exposes_refs_without_absolute_paths(ref_env, valid_api_key):
    headers = {"X-API-Key": valid_api_key}
    async with _client() as client:
        resp = await client.get(
            LIST_URL, params={"ref": f"mine/{MINE_SUBDIR}"}, headers=headers
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    expected_file = f"mine/{MINE_SUBDIR}/{MINE_FILE}"
    assert data["current_ref"] == f"mine/{MINE_SUBDIR}"
    assert data["parent_ref"] == "mine"
    assert data["items"], "子目录里应该能看到刚建的文件"
    assert data["items"][0]["ref"] == expected_file

    data_base = get_data_base_dir()
    refs = [data["current_ref"], data["parent_ref"]] + [
        item["ref"] for item in data["items"]
    ]
    for ref in refs:
        assert ref, "能被 ref 寻址的目录/条目都不该返回空 ref"
        assert not ref.startswith("/"), f"ref 不能是绝对路径：{ref}"
        assert data_base not in ref, f"ref 不能泄露部署路径：{ref}"
        assert "/Users/" not in ref and "/app/" not in ref
        assert SLUG not in ref, "别人的空间 slug 不能出现在 ref 里"


async def test_ref_takes_priority_over_path(ref_env, valid_api_key):
    """两个都给时 ref 优先（前端切 ref 期间旧链接可能同时带 path）。"""
    async with _client() as client:
        resp = await client.get(
            LIST_URL,
            params={"ref": f"mine/{MINE_SUBDIR}", "path": ref_env["private_root"]},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["current_path"] == ref_env["mine_dir"]


@pytest.mark.parametrize("token", [SLUG, SPACE_ID])
async def test_other_team_space_ref_is_403(ref_env, valid_api_key, token):
    """别人的空间：解析得到绝对路径，但 ACL 不给过 → 403（ref 不是授权凭据）。"""
    async with _client() as client:
        resp = await client.get(
            LIST_URL,
            params={"ref": f"team/{token}"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 403, resp.text
    assert "越权" in resp.json()["message"]


@pytest.mark.parametrize(
    "bad_ref",
    [
        "team/../..",  # URL 解码后的形态（请求里是 team%2F..%2F..）
        "team/..%2F..",  # 二次编码：URL 层解过一次码后还带 %2F，拒绝而不是猜
        f"team/{SLUG}/../../..",
        "mine/../..",
        "/Users/alice/data",
    ],
)
async def test_illegal_ref_is_400(ref_env, valid_api_key, bad_ref):
    async with _client() as client:
        resp = await client.get(
            LIST_URL, params={"ref": bad_ref}, headers={"X-API-Key": valid_api_key}
        )
    assert resp.status_code == 400, resp.text


async def test_unknown_team_space_is_403(ref_env, valid_api_key):
    """不存在与「存在但无权」统一 403：404/403 的差异本身就能探测空间是否存在。"""
    async with _client() as client:
        resp = await client.get(
            LIST_URL,
            params={"ref": f"team/{MISSING_SPACE}"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 403, resp.text


async def test_non_admin_user_ref_is_403(ref_env, valid_api_key):
    async with _client() as client:
        resp = await client.get(
            LIST_URL,
            params={"ref": f"user/{os.path.basename(ref_env['private_root'])}"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 403, resp.text


async def test_pub_ref_lists_public_roots(ref_env, valid_api_key):
    async with _client() as client:
        resp = await client.get(
            LIST_URL, params={"ref": "pub"}, headers={"X-API-Key": valid_api_key}
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["is_virtual_root"] is True
    assert data["is_public_dir"] is True
    assert data["current_ref"] == "pub"
    names = {item["name"] for item in data["items"]}
    # 平台公共只读根：branding / docs（本地开发库两者都存在）
    assert {"branding", "docs"} <= names
    for item in data["items"]:
        assert item["is_public"] is True
        assert item["ref"] and item["ref"].startswith("pub/")
        assert not item["ref"].startswith("/")
        assert get_data_base_dir() not in item["ref"]


async def test_preview_and_download_accept_ref(ref_env, valid_api_key):
    headers = {"X-API-Key": valid_api_key}
    file_ref = f"mine/{MINE_SUBDIR}/{MINE_FILE}"
    async with _client() as client:
        preview = await client.get(PREVIEW_URL, params={"ref": file_ref}, headers=headers)
        download = await client.get(DOWNLOAD_URL, params={"ref": file_ref}, headers=headers)
    assert preview.status_code == 200, preview.text
    assert preview.text == "hello ref"
    assert download.status_code == 200, download.text
    assert download.text == "hello ref"


async def test_ref_cannot_bypass_acl_on_file_endpoints(ref_env, valid_api_key):
    """文件级端点同样只有寻址权：别人的团队文件用 ref 也读不到。"""
    headers = {"X-API-Key": valid_api_key}
    leaked_ref = f"team/{SLUG}/财务/secret.txt"
    async with _client() as client:
        preview = await client.get(PREVIEW_URL, params={"ref": leaked_ref}, headers=headers)
        download = await client.get(DOWNLOAD_URL, params={"ref": leaked_ref}, headers=headers)
    assert preview.status_code == 403, preview.text
    assert download.status_code == 403, download.text


async def test_batch_download_accepts_refs(ref_env, valid_api_key):
    async with _client() as client:
        resp = await client.post(
            BATCH_DOWNLOAD_URL,
            json={"refs": [f"mine/{MINE_SUBDIR}/{MINE_FILE}"], "archive_name": "ref-pack"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"


async def test_preview_image_response_is_private_cacheable(ref_env, valid_api_key):
    """图片预览要带 `private` 缓存头，文本预览不带。

    缩略图与画布全靠这个端点出图，而它返回的是**原图**（环境里没有 Pillow，没有缩略图
    接口）：generated/ 里常见 5~7MB 一张。没有 Cache-Control 时每进一次目录都是真实
    GET——FileResponse 只带 ETag / Last-Modified，浏览器仍要逐个发条件请求，日志与磁盘
    IO 按图片张数放大。`private` 是硬要求：内容属于某个人/某个会话，不能落进 CDN 或
    代理的共享缓存。

    文本刻意不加：它的更新语义不同（用户可能反复改同一个文件再刷新），短缓存会让
    「改了看不到」，那是比多点几次更糟的体验。
    """
    headers = {"X-API-Key": valid_api_key}
    png_name = "pytest-cache-check.png"
    png_path = os.path.join(ref_env["private_root"], MINE_SUBDIR, png_name)
    # 1x1 透明 PNG：只求扩展名进白名单、内容能被当图片发出去
    with open(png_path, "wb") as handle:
        handle.write(
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
            )
        )
    try:
        async with _client() as client:
            image = await client.get(
                PREVIEW_URL,
                params={"ref": f"mine/{MINE_SUBDIR}/{png_name}"},
                headers=headers,
            )
            text = await client.get(
                PREVIEW_URL,
                params={"ref": f"mine/{MINE_SUBDIR}/{MINE_FILE}"},
                headers=headers,
            )
    finally:
        try:
            os.remove(png_path)
        except OSError:
            pass

    assert image.status_code == 200, image.text
    assert image.headers["content-type"].startswith("image/png")
    assert image.headers["cache-control"] == "private, max-age=300"
    assert text.status_code == 200, text.text
    assert "cache-control" not in text.headers
