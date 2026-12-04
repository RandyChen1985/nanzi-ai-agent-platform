"""资源化地址 ref 的纯逻辑：解析、拒绝、往返（规格 §13.2 / §13.3）。

覆盖三件事：

1. 四种前缀各自的解析口径（私有根 / 公共根查表 / 团队空间 id+slug / 管理员 root+user）；
2. 非法 ref 一律 400、非管理员用管理员前缀一律 403、空间不存在 404——**不做猜测式归一化**；
3. `build_ref()` 与 `resolve_ref()` 往返一致（path → ref → path）。

`team/<slug>` 的回退要查 `ai_fs_share_spaces`，所以那两条用例连真实开发库（`db_session`
连的就是开发库，见 conftest 护栏）；数据收在 `pytest-team-ref-*` 命名空间，清理带 WHERE，
目录只 rmdir 自己建的精确路径。其余用例用 monkeypatch 把数据根 / 私有根 / 技能根指到
tmp_path，不碰真实 data。
"""

import os

import pytest
from sqlalchemy import delete

from app.models.fs_share import FsShareGrant, FsShareSpace
from app.utils import fs_access
from app.utils.fs_ref import (
    REF_MINE,
    REF_PUBLIC,
    REF_ROOT,
    REF_TEAM,
    FsRefError,
    build_ref,
    resolve_ref,
)

# 团队空间测试数据的命名空间：主键与 slug 都带前缀，绝不碰真实空间。
SPACE_ID = "sp-pytest-team-ref-unit"
SLUG = "pytest-team-ref-unit"
DISABLED_ID = "sp-pytest-team-ref-unit-off"
DISABLED_SLUG = "pytest-team-ref-unit-off"


@pytest.fixture()
def ref_env(tmp_path, monkeypatch):
    """把数据根、私有根、技能根全部指到 tmp_path，并建好最小目录结构。"""
    base = tmp_path.resolve()
    data_root = base / "data"
    for name in ("branding", "docs", "skills"):
        (data_root / name).mkdir(parents=True)
    # basename 必须与 data/skills 同名，才能覆盖「同名根由 SKILLS_DIR 顶掉」这条口径
    skills_dir = base / "agents" / "skills"
    (skills_dir / "alpha-skill").mkdir(parents=True)
    workspaces_root = data_root / "agent_workspaces"
    private_root = workspaces_root / "alice__1"
    (private_root / "docs").mkdir(parents=True)
    (workspaces_root / "bob__9" / "docs").mkdir(parents=True)
    team_root = data_root / "team"
    (team_root / SLUG / "财务").mkdir(parents=True)

    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(fs_access, "get_platform_skills_root", lambda: str(skills_dir))
    monkeypatch.setattr(
        fs_access,
        "get_user_private_workspace_root",
        lambda user_info: (
            str(private_root) if (user_info or {}).get("user_id") else None
        ),
    )
    return {
        "base": base,
        "data_root": data_root,
        "skills_dir": skills_dir,
        "workspaces_root": workspaces_root,
        "private_root": private_root,
        "team_root": team_root,
        "team_space": team_root / SLUG,
    }


def _user(spaces: dict | None = None, **extra) -> dict:
    info = {
        "user_id": 1,
        "user_name": "alice",
        "role": "user",
        "fs_acl": {"spaces": spaces or {}},
    }
    info.update(extra)
    return info


def _admin() -> dict:
    return {"user_id": 99, "user_name": "admin", "role": "admin"}


def _team_snapshot() -> dict:
    return {
        SPACE_ID: {
            "slug": SLUG,
            "name": "财务共享",
            "owner": True,
            "prefixes": {"": "write"},
        }
    }


async def test_mine_resolves_private_root_and_children(ref_env):
    user = _user()
    assert await resolve_ref(REF_MINE, user, None) == str(ref_env["private_root"])
    assert await resolve_ref("mine/docs/a.md", user, None) == os.path.join(
        str(ref_env["private_root"]), "docs", "a.md"
    )


async def test_mine_without_private_workspace_is_403(ref_env):
    with pytest.raises(FsRefError) as exc:
        await resolve_ref(REF_MINE, {"role": "user"}, None)
    assert exc.value.status_code == 403


async def test_pub_resolves_by_root_basename(ref_env):
    user = _user()
    # `pub` = 公共根汇总 → data 根（列表端点据此渲染「公共资源」那一屏）
    assert await resolve_ref(REF_PUBLIC, user, None) == str(ref_env["data_root"])
    assert await resolve_ref("pub/docs/guide.md", user, None) == os.path.join(
        str(ref_env["data_root"]), "docs", "guide.md"
    )
    assert await resolve_ref("pub/branding/logo.png", user, None) == os.path.join(
        str(ref_env["data_root"]), "branding", "logo.png"
    )


async def test_pub_skills_resolves_to_skills_dir_not_data_skills(ref_env):
    """`pub/skills` 必须命中 `SKILLS_DIR`：data/skills 只是同名占位，内容不在这儿。"""
    resolved = await resolve_ref("pub/skills/alpha-skill/SKILL.md", _user(), None)
    assert resolved == os.path.join(str(ref_env["skills_dir"]), "alpha-skill", "SKILL.md")
    assert not resolved.startswith(str(ref_env["data_root"] / "skills"))
    # data/skills 同名占位写不出可往返的 ref（pub/skills 指到的是 SKILLS_DIR）→ 宁可 None
    assert build_ref(str(ref_env["data_root"] / "skills"), _user()) is None


async def test_pub_unknown_root_is_404(ref_env):
    with pytest.raises(FsRefError) as exc:
        await resolve_ref("pub/not-a-root", _user(), None)
    assert exc.value.status_code == 404


async def test_team_resolves_by_snapshot_space_id(ref_env):
    user = _user(_team_snapshot())
    assert await resolve_ref(f"{REF_TEAM}/{SPACE_ID}", user, None) == str(
        ref_env["team_space"]
    )
    assert await resolve_ref(f"{REF_TEAM}/{SPACE_ID}/财务/Q4.xlsx", user, None) == (
        os.path.join(str(ref_env["team_space"]), "财务", "Q4.xlsx")
    )


async def test_team_resolves_by_slug_through_database(ref_env, db_session):
    """快照里没命中（未授权 / 管理员）时按 slug 查库，只认启用中的空间。"""
    await _purge_space_rows(db_session)
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name="财务共享", owner_user_id=999, status=1)
    )
    await db_session.commit()
    try:
        # 普通用户没有该空间的快照，但 slug 在库里 → 解析成功（是否放行由 ACL 决定）
        assert await resolve_ref(f"{REF_TEAM}/{SLUG}/财务", _user(), db_session) == (
            os.path.join(str(ref_env["team_space"]), "财务")
        )
        # space_id 与快照无关时同样能解析（403 由调用方给出，而不是 404）
        assert await resolve_ref(f"{REF_TEAM}/{SPACE_ID}", _admin(), db_session) == str(
            ref_env["team_space"]
        )
    finally:
        await _purge_space_rows(db_session)
        _rmdir_team_dirs(ref_env)


async def test_team_disabled_or_unknown_space_is_403(ref_env, db_session):
    await _purge_space_rows(db_session)
    db_session.add(
        FsShareSpace(
            id=DISABLED_ID, slug=DISABLED_SLUG, name="停用", owner_user_id=999, status=0
        )
    )
    await db_session.commit()
    (ref_env["team_root"] / DISABLED_SLUG).mkdir(parents=True, exist_ok=True)
    try:
        with pytest.raises(FsRefError) as exc:
            await resolve_ref(f"{REF_TEAM}/{DISABLED_SLUG}", _admin(), db_session)
        # 停用 / 不存在 / 无权统一 403：404 与 403 的差异能探测空间是否存在
        assert exc.value.status_code == 403
        with pytest.raises(FsRefError) as exc:
            await resolve_ref(f"{REF_TEAM}/{DISABLED_ID}", _admin(), db_session)
        assert exc.value.status_code == 403
        with pytest.raises(FsRefError) as exc:
            await resolve_ref(f"{REF_TEAM}/pytest-team-ref-missing", _admin(), db_session)
        assert exc.value.status_code == 403
    finally:
        await _purge_space_rows(db_session)
        _rmdir_team_dirs(ref_env)


async def test_root_and_user_are_admin_only(ref_env):
    with pytest.raises(FsRefError) as exc:
        await resolve_ref(REF_ROOT, _user(), None)
    assert exc.value.status_code == 403
    with pytest.raises(FsRefError) as exc:
        await resolve_ref("user/bob__9", _user(), None)
    assert exc.value.status_code == 403


async def test_admin_resolves_root_and_other_user_workspace(ref_env):
    admin = _admin()
    assert await resolve_ref(REF_ROOT, admin, None) == str(ref_env["data_root"])
    assert await resolve_ref("user/bob__9", admin, None) == str(
        ref_env["workspaces_root"] / "bob__9"
    )
    assert await resolve_ref("user/bob__9/docs/a.md", admin, None) == str(
        ref_env["workspaces_root"] / "bob__9" / "docs" / "a.md"
    )


@pytest.mark.parametrize(
    "bad_ref",
    [
        "",  # 空串
        "/Users/alice/data",  # 绝对路径
        "C:/Users/alice",  # Windows 绝对路径（前缀未知，同样拒）
        "mine/../etc/passwd",  # ..
        "mine/..",  # 末尾 ..
        "team/../..",
        "team/../../pub",
        "mine/./docs",  # . 自指段
        "mine//docs",  # 空段
        "mine/",  # 尾随空段
        "unknown/x",  # 未知前缀
        "root/sub",  # root 不接受子路径
        "user",  # user 缺 user_key
        "user/",  # 空段
        "Mine",  # 前缀大小写敏感
        "mine/a\\b",  # 反斜杠
        "mine/a\x00b",  # 控制字符
        "team/..%2F..",  # 二次编码的分隔符：URL 层已解过一次码，这里再出现就是被编码了
        "mine/a%2Fb",  # 同上（也是 build_ref 拒绝表达的形态）
        "mine/%2e%2e/etc",  # 二次编码的点段
    ],
)
async def test_invalid_ref_is_400(ref_env, bad_ref):
    """非法语法一律 400，且对管理员也一样——不因为"是管理员"就放宽语法。"""
    with pytest.raises(FsRefError) as exc:
        await resolve_ref(bad_ref, _admin(), None)
    assert exc.value.status_code == 400, bad_ref


async def test_build_ref_round_trip_private_and_public(ref_env):
    user = _user()
    cases = [
        str(ref_env["private_root"]),
        str(ref_env["private_root"] / "docs" / "a.md"),
        str(ref_env["data_root"] / "docs"),
        str(ref_env["data_root"] / "docs" / "guide.md"),
        str(ref_env["skills_dir"] / "alpha-skill" / "SKILL.md"),
    ]
    for path in cases:
        ref = build_ref(path, user)
        assert ref is not None, path
        assert not ref.startswith("/") and str(ref_env["base"]) not in ref
        assert await resolve_ref(ref, user, None) == fs_access.canonical_fs_path(path)


async def test_build_ref_round_trip_team(ref_env):
    user = _user(_team_snapshot())
    for path in (
        str(ref_env["team_space"]),
        str(ref_env["team_space"] / "财务" / "Q4.xlsx"),
    ):
        ref = build_ref(path, user)
        assert ref is not None, path
        assert ref.startswith(f"{REF_TEAM}/{SPACE_ID}")
        # 第二段必须是 space_id：磁盘 slug 不能出现在地址栏里
        assert ref.split("/")[1] == SPACE_ID
        assert await resolve_ref(ref, user, None) == fs_access.canonical_fs_path(path)
    assert build_ref(str(ref_env["team_space"]), user) == f"{REF_TEAM}/{SPACE_ID}"


async def test_build_ref_round_trip_admin_root_and_user(ref_env):
    admin = _admin()
    for path in (
        str(ref_env["data_root"]),
        str(ref_env["workspaces_root"] / "bob__9"),
        str(ref_env["workspaces_root"] / "bob__9" / "docs" / "a.md"),
    ):
        ref = build_ref(path, admin)
        assert ref is not None, path
        assert await resolve_ref(ref, admin, None) == fs_access.canonical_fs_path(path)
    assert build_ref(str(ref_env["data_root"]), admin) == REF_ROOT
    assert build_ref(str(ref_env["workspaces_root"] / "bob__9"), admin) == "user/bob__9"


async def test_build_ref_returns_none_when_unrepresentable(ref_env):
    admin = _admin()
    # 管理员浏览 data 下没有资源语义的子目录：前端回退 path
    unlabeled = ref_env["data_root"] / "uploads"
    unlabeled.mkdir()
    assert build_ref(str(unlabeled), admin) is None
    # 普通用户：没有快照的团队空间目录表达不出来（不然等于把 slug 拼进地址栏）
    assert build_ref(str(ref_env["team_space"]), _user()) is None
    # 普通用户看到别人的工作区（正常情况下压根不会下发，这里只验证不瞎编 ref）
    assert build_ref(str(ref_env["workspaces_root"] / "bob__9"), _user()) is None


async def test_build_ref_skips_unencodable_segments(ref_env):
    """文件名里带反斜杠 / 控制字符 / 二次编码形态时宁可不给 ref，也不能给出解不回来的 ref。"""
    for name in ("a\\b.md", "a%2Fb.md", "a%2e%2e.md"):
        weird = ref_env["private_root"] / "docs" / name
        assert build_ref(str(weird), _user()) is None, name


async def _purge_space_rows(db_session) -> None:
    await db_session.execute(
        delete(FsShareGrant).where(FsShareGrant.space_id.in_([SPACE_ID, DISABLED_ID]))
    )
    await db_session.execute(
        delete(FsShareSpace).where(FsShareSpace.id.in_([SPACE_ID, DISABLED_ID]))
    )
    await db_session.commit()


def _rmdir_team_dirs(ref_env) -> None:
    """只删本文件建的空目录（rmdir 不递归，非空即静默失败）。"""
    for slug, sub in ((SLUG, "财务"), (DISABLED_SLUG, None)):
        root = ref_env["team_root"] / slug
        if sub:
            try:
                os.rmdir(root / sub)
            except OSError:
                pass
        try:
            os.rmdir(root)
        except OSError:
            pass
    try:
        os.rmdir(ref_env["team_root"])
    except OSError:
        pass
