"""团队空间与目录级授权的接口。

命名刻意与 `fs.py` 分开：那个文件已 2781 行，团队空间的授权语义（谁能改授权、继承来源、
生效预览）与普通文件操作不是一回事，混在一起以后没人敢改。
"""
from __future__ import annotations

import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.models.department import (
    DEPARTMENT_STATUS_ENABLED,
    Department,
    UserDepartment,
)
from app.models.fs_share import (
    PERMISSIONS,
    SPACE_STATUS_DISABLED,
    SPACE_STATUS_ENABLED,
    TARGET_TYPES,
    TARGET_USER,
    FsShareGrant,
    FsShareSpace,
)
from app.models.permission import Role
from app.models.user import USER_STATUS_ENABLED, User
from app.schemas.response import StandardResponse
from app.services.fs_share_access import build_acl_snapshot, invalidate_acl_snapshot
from app.services.fs_share_policy import effective_permission, normalize_rel_path, rel_path_covers
from app.api.v1.endpoints.fs import hydrate_fs_acl
from app.utils.fs_access import get_team_root, is_fs_admin

# 与 fs.py 同一套 ACL 水合：`_hydrate_fs_acl` 在 Task 6 里已改成公开名 `hydrate_fs_acl`，
# 两个 router 共用同一个依赖，保证「路由级依赖 + 端点」拿到的是同一个 user_info dict。
router = APIRouter(dependencies=[Depends(hydrate_fs_acl)])

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

logger = logging.getLogger(__name__)


class SpaceCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=255)
    slug: Optional[str] = Field(
        None, description="磁盘目录名；不传则自动生成（小写字母/数字/连字符）"
    )


class SpaceItem(BaseModel):
    id: str
    slug: str
    name: str
    description: Optional[str] = None
    owner_user_id: int
    # 当前用户在**空间根**的权限。`None` 表示「根上没授权，只有某些子目录被授权」：
    # 前端据此显示中性的「权限未知」，绝不回落成 `"read"`——把「只在 docs 可读」
    # 写成「整个空间只读」会误导用户以为别处也能看。
    my_permission: Optional[str] = None
    is_owner: bool = False
    member_count: int = 0


class SpaceListResponse(BaseModel):
    spaces: List[SpaceItem]


def _slugify(name: str) -> str:
    lowered = name.strip().lower()
    ascii_part = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if len(ascii_part) >= 2:
        return ascii_part[:48]
    # 纯中文名转不出 ascii：落到 space-<8位>，避免出现空的或纯非 ascii 目录名
    return f"space-{uuid.uuid4().hex[:8]}"


def _space_dir(slug: str) -> str:
    return os.path.join(get_team_root(), slug)


def _space_dir_has_entries(directory: str) -> bool:
    """目录是否存在且有内容；读不了目录时报可读的 500，而不是让 OSError 变成无上下文的 500。

    `os.listdir` 在权限不足（EACCES）、路径被换成文件（ENOTDIR）时都会抛：这种情况下
    「是否为空」根本无法确认，绝不能当成「空目录」放过去——那会让新建空间认领一个
    读不到的目录，把别人的数据直接交出去。所以这里直接失败，并带上可读原因。
    """
    if not os.path.isdir(directory):
        return False
    try:
        return bool(os.listdir(directory))
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"无法读取空间目录 {directory} 的内容，已中止创建: {exc}",
        ) from exc


def _uid(user_info: Dict[str, Any]) -> int:
    """身份字典的用户 id：认证层是 `user_id`（字符串），内部路径可能给 `id`。"""
    raw = user_info.get("user_id")
    if raw in (None, ""):
        raw = user_info.get("id")
    return int(raw or 0)


def _assert_space_admin(space: FsShareSpace, user_info: Dict[str, Any]) -> None:
    if is_fs_admin(user_info):
        return
    if int(space.owner_user_id or 0) == _uid(user_info):
        return
    raise HTTPException(status_code=403, detail="只有空间所有者或平台管理员可以管理该空间。")


async def _load_space(db: AsyncSession, space_id: str) -> FsShareSpace:
    space = (
        await db.execute(select(FsShareSpace).where(FsShareSpace.id == space_id))
    ).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail="空间不存在。")
    return space


def _space_root_permission(entry: Dict[str, Any], *, is_owner: bool) -> Optional[str]:
    """空间根的**真实**权限（展示口径）。

    - 所有者恒 `write`（与 `fs_access._team_permission` 同口径，否则抽屉显示只读而实际能写）；
    - 其余严格按根前缀算，根上没有授权就返回 `None`。**不再回落成 `"read"`**：
      只有 `/docs` 授权的成员在根上本来就没有权限，标成只读会让用户以为兄弟目录也能看。
    """
    if is_owner or bool(entry.get("owner")):
        return "write"
    return effective_permission(entry.get("prefixes") or {}, "")


def _space_item(
    space: FsShareSpace,
    entry: Dict[str, Any],
    user_info: Dict[str, Any],
) -> SpaceItem:
    """把空间行 + 快照条目拼成接口返回项（列表 / 创建 / 改名共用同一口径）。"""
    is_owner = int(space.owner_user_id or 0) == _uid(user_info)
    permission = (
        # 平台管理员：UI 里要能进任何空间做「兜底管理」，与 `is_team_path_allowed` 的
        # 管理员分支同口径（管理员恒可读写全部团队路径）。
        "write" if is_fs_admin(user_info) else _space_root_permission(entry, is_owner=is_owner)
    )
    return SpaceItem(
        id=space.id,
        slug=space.slug,
        name=space.name,
        description=space.description,
        owner_user_id=int(space.owner_user_id or 0),
        my_permission=permission,
        is_owner=is_owner,
    )


@router.post("/team-spaces", response_model=StandardResponse[SpaceItem])
async def create_space(
    body: SpaceCreateRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """建空间 = 建目录 + 写记录。owner 恒为当前用户，因此创建后立刻可读写。"""
    # `min_length=1` 挡不住全空白：`"   "` 会落库成一个没有名字的空间，列表里只显示空白行。
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="空间名称不能为空。")
    slug = (body.slug or "").strip().lower() or _slugify(body.name)
    if not _SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="目录名只能包含小写字母、数字与连字符，长度 2~63。",
        )
    exists = (
        await db.execute(select(FsShareSpace.id).where(FsShareSpace.slug == slug))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=409, detail="该目录名已被占用，请换一个。")

    directory = _space_dir(slug)
    # 不能 `exist_ok=True` 直接复用已存在的目录：盘上若留着一个非空 `<data>/team/<slug>`
    # （手工建的、或历史上删了一半的），新空间会把这个目录连同里面的文件一起「认领」，
    # 等于把别人的数据直接交给新所有者。已有内容就要求换个名字。
    if _space_dir_has_entries(directory):
        raise HTTPException(
            status_code=409,
            detail="该目录名在磁盘上已被占用（非空），请换一个空间名。",
        )
    try:
        os.makedirs(directory, mode=0o770, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"创建空间目录失败: {exc}") from exc

    space = FsShareSpace(
        id=str(uuid.uuid4()),
        slug=slug,
        name=body.name.strip(),
        owner_user_id=_uid(user_info),
        description=(body.description or "").strip() or None,
        status=SPACE_STATUS_ENABLED,
    )
    db.add(space)
    try:
        await db.commit()
    except IntegrityError as exc:
        # 并发创建同名 slug：先查后插之间的窗口撞唯一键，回 409 而不是 500
        await db.rollback()
        raise HTTPException(status_code=409, detail="该目录名已被占用，请换一个。") from exc
    await invalidate_acl_snapshot([_uid(user_info)])

    # 刚建的空间由当前用户独占：直接按「所有者」口径返回，不走快照（缓存刚被失效）。
    return StandardResponse(data=_space_item(space, {"owner": True}, user_info))


@router.get("/team-spaces", response_model=StandardResponse[SpaceListResponse])
async def list_spaces(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """返回当前用户**有权限**的空间：没授权的空间不出现，不是显示成不可点。

    平台管理员例外：`is_fs_admin` 恒返回**全部启用空间**（`my_permission="write"`，
    `is_owner` 仍按真实 owner 算）。否则管理员在 UI 里看不到任何自己未参与的空间，
    「管理员兜底管理」就等于不存在——未授权空间里的授权、回收站都没人能给成员救。
    """
    from app.services.fs_share_access import hydrate_acl_snapshot

    snapshot = await hydrate_acl_snapshot(db, user_info)
    spaces_acl = snapshot.get("spaces") or {}
    is_admin = is_fs_admin(user_info)
    if not spaces_acl and not is_admin:
        return StandardResponse(data=SpaceListResponse(spaces=[]))

    conditions = [FsShareSpace.status == SPACE_STATUS_ENABLED]
    if not is_admin:
        conditions.append(FsShareSpace.id.in_(list(spaces_acl)))
    rows = (await db.execute(select(FsShareSpace).where(*conditions))).scalars().all()

    items: list[SpaceItem] = [
        _space_item(space, spaces_acl.get(space.id) or {}, user_info) for space in rows
    ]
    items.sort(key=lambda item: item.name)
    return StandardResponse(data=SpaceListResponse(spaces=items))


class SpaceUpdateRequest(BaseModel):
    """改名 / 停用。**刻意不支持改 slug**：slug 是磁盘目录名，改名只能改展示名。"""

    name: Optional[str] = Field(None, min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=255)
    status: Optional[int] = Field(None, description="0=停用 1=启用")


@router.patch("/team-spaces/{space_id}", response_model=StandardResponse[SpaceItem])
async def update_space(
    space_id: str,
    body: SpaceUpdateRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """改展示名 / 描述 / 停用。slug 与磁盘目录永不变（改了会让所有旧路径与分享失效）。

    停用（status=0）的含义是「对所有人不可见且只读」：快照构建只取启用中的空间，
    所以停用后下一次快照重建时这个空间会整体消失——这也是为什么下面要主动失效。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)

    if body.name is not None:
        space.name = body.name.strip()
    if body.description is not None:
        space.description = body.description.strip() or None
    if body.status is not None:
        if body.status not in (0, 1):
            raise HTTPException(status_code=400, detail="status 只能是 0（停用）或 1（启用）。")
        if body.status == 1 and not os.path.isdir(_space_dir(space.slug)):
            # 软删除会把目录移走：这时再「启用」等于给所有人一个空空间，
            # 用户会以为资料丢了。要恢复必须由运维把目录移回来。
            raise HTTPException(
                status_code=400,
                detail="空间目录已被移除（软删除），请先由管理员把目录移回 data/team/ 下再启用。",
            )
        space.status = body.status

    await db.commit()
    # 所有者恒失效；停用会影响所有成员，但成员集合没查（与授权变更同一取舍：最迟 60s 收敛）
    await invalidate_acl_snapshot([_uid(user_info), int(space.owner_user_id or 0)])

    snapshot = await build_acl_snapshot(db, user_info)
    entry = (snapshot.get("spaces") or {}).get(space.id) or {}
    return StandardResponse(data=_space_item(space, entry, user_info))


# --------------------------------------------------------------------------- #
# 空间删除（软删除）+ 授权对象候选
#
# 删除刻意**不** `rmtree`：团队空间里是别人共享的正式资料，误删不可恢复。这里只做两件事：
# `status=0`（快照只取启用空间，因此立刻对所有人不可见）+ 把磁盘目录整体**移动**到
# `<data>/team/.deleted/<slug>-<epoch>`，需要时人工移回来即可。
#
# 候选接口单独实现、**不**复用 `/api/portal/management/users` 等管理后台接口：那几个接口
# 要求菜单级权限，普通空间所有者（非管理员）根本调不通，而授权对象选择器是所有者日常操作。
# 代价是这里必须自己把返回字段收敛到「授权需要的最小集」，绝不带出手机号 / 邮箱 / openid。
# --------------------------------------------------------------------------- #

DELETED_DIR_NAME = ".deleted"

CANDIDATE_USER_LIMIT = 30
CANDIDATE_DEPT_LIMIT = 1000


class SpaceDeleteResult(BaseModel):
    id: str
    slug: str
    deleted: bool = True


class CandidateUser(BaseModel):
    id: int
    name: str
    user_name: str
    dept_name: Optional[str] = None


class CandidateDept(BaseModel):
    id: int
    name: str
    path: str
    depth: int


class CandidateRole(BaseModel):
    id: int
    name: str


class GrantCandidatesResponse(BaseModel):
    users: List[CandidateUser]
    depts: List[CandidateDept]
    roles: List[CandidateRole]


def _deleted_root() -> str:
    return os.path.join(get_team_root(), DELETED_DIR_NAME)


def _unique_deleted_target(slug: str) -> str:
    """`<slug>-<epoch>`；同一秒内同名目录已存在时追加序号，避免 rename 直接失败。

    正常路径不会撞名（slug 全局唯一，且软删除后原目录已不在），但手工把目录移回来、
    再删一次就可能撞；这里宁可多一个后缀，也不把一个可恢复的目录变成 500。

    撞到上限时抛 `OSError` 而不是 HTTPException：调用方用同一段「恢复 status」逻辑
    处理所有「目录没移成」的分支，不用为错误类型再分叉。
    """
    stamp = int(time.time())
    root = _deleted_root()
    candidate = os.path.join(root, f"{slug}-{stamp}")
    if not os.path.exists(candidate):
        return candidate
    for index in range(2, 100):
        candidate = os.path.join(root, f"{slug}-{stamp}-{index}")
        if not os.path.exists(candidate):
            return candidate
    raise OSError("目标目录名已被占用（同名后缀已用满）")


def _path_depth(path: str | None) -> int:
    """物化路径层级数：`/1/2/` 是 2 层，`/15/` 是 1 层（与 DepartmentService 同口径）。"""
    return len([part for part in str(path or "").split("/") if part])


@router.delete("/team-spaces/{space_id}", response_model=StandardResponse[SpaceDeleteResult])
async def delete_space(
    space_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """软删除空间：停用 + 目录移入 `.deleted/`，**绝不**真删文件。

    顺序是「先停用并落库，再移动目录」而不是反过来：
    - 先移动的话，移动成功但后续 commit 失败 = 目录没了而空间仍启用，成员点进去是空目录；
    - 先停用最坏只是「空间不可见、目录还在原处」，内容完好，人工改回 status 即可恢复。
    移动失败时把 status 改回原值再返回 500，不留下「删了一半」的状态。

    回滚前先确认**源目录仍存在**：并发删除（另一个请求或运维手工清理）把目录移走时，
    `os.rename` 会抛 `FileNotFoundError`，此时若照着「移动失败」回滚 status，就会把一个
    已经删掉的空间「复活」成一个启用但没有目录的空壳——成员点进去是空的，还可能被重新
    建目录「认领」。目录已不在就视为删除已完成，保持 disabled 并幂等成功。

    幂等：目录已经不存在（重复删除 / 人工清理过）视为成功，不再尝试移动、也不报错。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)

    # commit 之后对象仍可用（`expire_on_commit=False`），但仍先取出来：
    # 回滚 status 的那条分支里对象会被标记过期，之后读属性会触发隐式 IO。
    slug = space.slug
    owner_user_id = int(space.owner_user_id or 0)
    previous_status = int(space.status if space.status is not None else SPACE_STATUS_ENABLED)
    actor_user_id = _uid(user_info)

    space.status = SPACE_STATUS_DISABLED
    await db.commit()

    source = _space_dir(slug)
    if os.path.exists(source):
        try:
            target = _unique_deleted_target(slug)
            os.makedirs(_deleted_root(), mode=0o770, exist_ok=True)
            os.rename(source, target)
        except OSError as exc:
            # 目录已经不在（并发删除赢了这次竞态）：删除目标已达成，保持 disabled。
            if not os.path.exists(source):
                logger.info(
                    "[fs_team] 空间 %s 的目录在移动前已被并发移除，按删除成功处理: %s",
                    slug,
                    exc,
                )
            else:
                space.status = previous_status
                await db.commit()
                await invalidate_acl_snapshot([owner_user_id, actor_user_id])
                raise HTTPException(
                    status_code=500,
                    detail=f"空间目录移动失败，已恢复启用状态: {exc}",
                ) from exc

    # 停用会影响所有成员，但成员集合没查（与授权变更同一取舍：最迟 60s 收敛）。
    await invalidate_acl_snapshot([owner_user_id, actor_user_id])
    return StandardResponse(data=SpaceDeleteResult(id=space.id, slug=slug, deleted=True))


@router.get(
    "/team-spaces/{space_id}/grant-candidates",
    response_model=StandardResponse[GrantCandidatesResponse],
)
async def grant_candidates(
    space_id: str,
    q: str = Query("", description="按账号名 / 姓名模糊过滤用户；部门与角色全量返回"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """授权对象候选：可选用户 / 部门 / 角色。

    权限口径与授权 CRUD 一致（`_assert_space_admin`），因此**空间所有者**能直接用；
    这也是不能复用管理后台那三个接口的原因（它们要求菜单权限，普通所有者会 403）。

    字段刻意只给「授权需要的最小集」：用户只有 `id/name/user_name/dept_name`，
    邮箱、手机号、openid、额外资料一概不返回——这里只需要让人选中，不需要身份画像。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)

    keyword = (q or "").strip()
    user_filters = [User.status == USER_STATUS_ENABLED]
    if keyword:
        # 与 `/management/users` 的 search 同一口径（不加 LIKE 转义）：用户在搜索框里
        # 打 `%` 时按通配符解释是可以接受的，两个入口行为一致比各自「更正确」更重要。
        pattern = f"%{keyword}%"
        user_filters.append(
            or_(User.user_name.like(pattern), User.real_name.like(pattern))
        )
    user_rows = (
        await db.execute(
            select(User.id, User.user_name, User.real_name)
            .where(*user_filters)
            .order_by(User.user_name.asc(), User.id.asc())
            .limit(CANDIDATE_USER_LIMIT)
        )
    ).all()

    # 主部门名：一次 IN 查询批量取，禁止逐行查。`is_primary` 是唯一真源（`users.dept_code`
    # 只是派生快照，可能因历史数据没同步）；排序把主部门放最前，没有主部门的历史账号
    # 退化成「path 最浅的那个」，与 `DepartmentService.choose_primary_after_removal` 同口径。
    dept_name_by_user: Dict[int, str] = {}
    user_ids = [int(row.id) for row in user_rows]
    if user_ids:
        dept_rows = (
            await db.execute(
                select(UserDepartment.user_id, Department.name)
                .join(Department, Department.id == UserDepartment.dept_id)
                .where(UserDepartment.user_id.in_(user_ids))
                .order_by(UserDepartment.is_primary.desc(), Department.path.asc())
            )
        ).all()
        for uid, dept_name in dept_rows:
            dept_name_by_user.setdefault(int(uid), dept_name)

    users = [
        CandidateUser(
            id=int(row.id),
            # 展示名优先真名；没填真名的老账号回落账号名
            name=(str(row.real_name or "").strip() or row.user_name),
            user_name=row.user_name,
            dept_name=dept_name_by_user.get(int(row.id)),
        )
        for row in user_rows
    ]

    # 部门规模是「人力组织树」量级，全量下发比让前端拼搜索省事；上限只是兜底护栏。
    # 按 path 排序后前端可以直接顺序渲染成树，depth 由 path 段数推出（不额外查 parent 链）。
    dept_rows = (
        await db.execute(
            select(Department.id, Department.name, Department.path)
            .where(Department.status == DEPARTMENT_STATUS_ENABLED)
            .order_by(Department.path.asc(), Department.id.asc())
            .limit(CANDIDATE_DEPT_LIMIT)
        )
    ).all()
    depts = [
        CandidateDept(
            id=int(dept_id), name=name, path=str(path or ""), depth=_path_depth(path)
        )
        for dept_id, name, path in dept_rows
    ]

    role_rows = (
        await db.execute(select(Role.id, Role.name).order_by(Role.id.asc()))
    ).all()
    roles = [CandidateRole(id=int(role_id), name=name) for role_id, name in role_rows]

    return StandardResponse(
        data=GrantCandidatesResponse(users=users, depts=depts, roles=roles)
    )


# --------------------------------------------------------------------------- #
# 目录级授权 CRUD + 生效预览
#
# `target_type` / `permission` 用 Literal 而不是 `str` + 手工校验：非法值在 Pydantic
# 边界上就被拒（本项目 `validation_exception_handler` 统一转成 400），不会有一行坏数据
# 落进库。端点里仍保留模型常量集合的校验作第二道，防止以后有人把 Literal 改宽而忘了
# 同步 `TARGET_TYPES` / `PERMISSIONS`。
# --------------------------------------------------------------------------- #


async def _resolve_target_names(db: AsyncSession, grants) -> dict[tuple[str, int], str]:
    """把授权对象 ID 批量解析成可读名（一次三查，绝不逐条查库）。

    只取展示名：用户用 `real_name or user_name`，部门用 `name`，角色用 `name`。
    查不到（对象已删）时不抛错——授权行留着，前端显示「已失效对象 #id」。
    """
    from app.models.department import Department
    from app.models.permission import Role
    from app.models.user import User

    user_ids = {int(g.target_id) for g in grants if g.target_type == "user"}
    dept_ids = {int(g.target_id) for g in grants if g.target_type == "dept"}
    role_ids = {int(g.target_id) for g in grants if g.target_type == "role"}

    names: dict[tuple[str, int], str] = {}
    if user_ids:
        rows = (
            await db.execute(
                select(User.id, User.user_name, User.real_name).where(User.id.in_(user_ids))
            )
        ).all()
        for row in rows:
            names[("user", int(row.id))] = str(row.real_name or row.user_name or row.id)
    if dept_ids:
        rows = (
            await db.execute(select(Department.id, Department.name).where(Department.id.in_(dept_ids)))
        ).all()
        for row in rows:
            names[("dept", int(row.id))] = str(row.name or row.id)
    if role_ids:
        rows = (
            await db.execute(select(Role.id, Role.name).where(Role.id.in_(role_ids)))
        ).all()
        for row in rows:
            names[("role", int(row.id))] = str(row.name or row.id)
    return names


class GrantItem(BaseModel):
    target_type: Literal["user", "dept", "role"]
    target_id: int
    permission: Literal["read", "write"] = "read"
    include_children: bool = False
    # 回显名（人名 / 部门名 / 角色名）。前端只拿到 ID 的话，名单里只能显示「成员 #12」，
    # 用户没法核对自己到底授权给了谁；候选接口只返回前 N 个，也覆盖不到历史授权对象。
    target_name: Optional[str] = None


class GrantListResponse(BaseModel):
    rel_path: str
    grants: List[GrantItem]


#: 单个目录一次最多提交的授权对象数。
#: 前端抽屉是「一个人/部门/角色一行」，正常规模几十行；200 是护栏而不是业务上限——
#: 没有它，一次 PUT 可能塞进几万条（每条一个 INSERT），请求会在事务里长时间占着连接。
MAX_GRANTS_PER_REL_PATH = 200


class GrantReplaceRequest(BaseModel):
    rel_path: str = ""
    grants: List[GrantItem] = Field(
        default_factory=list,
        max_length=MAX_GRANTS_PER_REL_PATH,
        description=f"该目录的完整授权名单，单次最多 {MAX_GRANTS_PER_REL_PATH} 条",
    )


class EffectiveEntry(BaseModel):
    target_type: str
    target_id: int
    permission: str
    include_children: bool = False
    rel_path: str
    inherited: bool
    target_name: Optional[str] = None


class EffectiveResponse(BaseModel):
    rel_path: str
    my_permission: Optional[str] = None
    chain: List[EffectiveEntry]


def _normalize_rel(raw: str | None) -> str:
    """授权路径统一口径；`..` 与超长路径在这里变成 400，而不是变成数据库错。

    「原始非空但 strip 后为空」（例如 `"   "`）也要 400：静默把它当成「空间根」会让
    用户在某个目录的抽屉里输入空白，结果改的是**整个空间**的授权——一次误操作就能给
    全公司开权限，而且界面上完全看不出来。
    """
    raw_text = str(raw or "")
    if raw_text and not raw_text.strip():
        raise HTTPException(
            status_code=400,
            detail="授权路径不能是空白字符串；要操作空间根请显式留空。",
        )
    try:
        return normalize_rel_path(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _dedupe_grants(grants: List[GrantItem]) -> List[GrantItem]:
    """按 `(target_type, target_id)` 去重，**后出现的覆盖先出现的**。

    唯一键 `ux_fs_share_grants_target` 是 `(space_id, rel_path, target_type, target_id)`，
    同一对象在同一个 `rel_path` 下重复提交时，不去重就会第二条 INSERT 撞键 → 500。
    「后者覆盖前者」而不是「报错拒绝」：前端名单里同一人多行时，用户看到的就是最后
    那一行的设置，接口按同一语义落库，避免一次保存失败要用户自己找出重复行。

    保留出现顺序（dict 插入序），删除后的 `list()` 仍按提交顺序返回。
    """
    deduped: Dict[tuple[str, int], GrantItem] = {}
    for grant in grants:
        deduped[(grant.target_type, int(grant.target_id))] = grant
    return list(deduped.values())


@router.get("/team-spaces/{space_id}/grants", response_model=StandardResponse[GrantListResponse])
async def list_grants(
    space_id: str,
    rel_path: str = Query("", description="相对空间根；空串=空间根"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """读某个目录的授权名单（只读该路径一层，不含父目录继承）。"""
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)
    target = _normalize_rel(rel_path)

    rows = (
        await db.execute(
            select(FsShareGrant).where(
                FsShareGrant.space_id == space_id, FsShareGrant.rel_path == target
            )
        )
    ).scalars().all()
    names = await _resolve_target_names(db, rows)
    return StandardResponse(data=GrantListResponse(
        rel_path=target,
        grants=[
            GrantItem(target_type=row.target_type, target_id=int(row.target_id),
                      permission=row.permission, include_children=bool(row.include_children),
                      target_name=names.get((row.target_type, int(row.target_id))))
            for row in rows
        ],
    ))


@router.put("/team-spaces/{space_id}/grants", response_model=StandardResponse[GrantListResponse])
async def replace_grants(
    space_id: str,
    body: GrantReplaceRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """整体提交一个目录的授权集合：先删该目录旧记录再插入。

    为什么整体提交：UI 上就是「这个目录的名单」，逐条增删会让「移除」与「没保存」两种
    状态在页面上分不清；整体提交天然幂等。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)

    target = _normalize_rel(body.rel_path)
    grants = _dedupe_grants(body.grants)
    for grant in grants:
        if grant.target_type not in TARGET_TYPES:
            raise HTTPException(status_code=400, detail="不支持的授权对象类型。")
        if grant.permission not in PERMISSIONS:
            raise HTTPException(status_code=400, detail="不支持的权限级别。")

    # 失效名单必须在 DELETE **之前**取：整体提交时「被移除的人」只存在于旧名单里，
    # 删除之后再也查不到。漏掉他们的后果是——撤销授权后其缓存快照仍有写权限，
    # 最迟 60s（快照 TTL）内仍能真实写入，用户会以为「撤权没生效」。
    previous_user_ids = {
        int(target_id)
        for (target_id,) in (
            await db.execute(
                select(FsShareGrant.target_id).where(
                    FsShareGrant.space_id == space_id,
                    FsShareGrant.rel_path == target,
                    FsShareGrant.target_type == TARGET_USER,
                )
            )
        ).all()
    }

    # 先落 DELETE 再 add：core 语句立即执行，插入拖到 commit 的 flush，不会出现
    # 「同一 flush 里 INSERT 先于 DELETE」而撞唯一键的顺序问题。
    await db.execute(FsShareGrant.__table__.delete().where(
        FsShareGrant.space_id == space_id, FsShareGrant.rel_path == target
    ))
    for grant in grants:
        db.add(FsShareGrant(
            space_id=space_id, rel_path=target,
            target_type=grant.target_type, target_id=int(grant.target_id),
            include_children=bool(grant.include_children),
            permission=grant.permission,
            created_by=_uid(user_info),
        ))
    await db.commit()

    # 主动失效：授权变更必须让下一次请求（尤其**新被授权的人**）看到新结果。
    #
    # 已知取舍：这里只清「本次涉及的个人用户 + 旧名单里的个人用户 + 空间所有者」的缓存，
    # **不**去查部门成员与角色成员列表——那要么逐层递归部门树、要么全表扫角色关系，
    # 一次保存变成一串 N+1 查询。代价是：改了 dept / role 授权后，那些成员的缓存最迟
    # 60s（快照 TTL）才收敛。规格接受这个延迟，所以文案里不要写「立即生效」。
    # 清理悬挂行的维护脚本同理不做，见 `app/models/fs_share.py` 的文件头说明。
    affected = {int(g.target_id) for g in grants if g.target_type == TARGET_USER}
    affected |= previous_user_ids
    affected.add(int(space.owner_user_id or 0))
    await invalidate_acl_snapshot(affected)

    names = await _resolve_target_names(db, grants)
    return StandardResponse(data=GrantListResponse(
        rel_path=target,
        grants=[
            grant.model_copy(update={"target_name": names.get((grant.target_type, int(grant.target_id)))})
            for grant in grants
        ],
    ))


@router.get("/team-spaces/{space_id}/effective", response_model=StandardResponse[EffectiveResponse])
async def effective_grants(
    space_id: str,
    rel_path: str = Query("", description="相对空间根"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """该路径的**继承来源链**：UI 用它解释「为什么我在这里能编辑 / 只能读」。

    `chain` 列的是「覆盖到该路径的所有授权行」，带 `inherited` 标记（来自父目录=真）。
    它是解释性数据，不是鉴权输入：真正的判定口径始终是 `my_permission`，由
    `effective_permission` 按「最深前缀说了算」算出来。

    `my_permission` 的口径与 `fs_access._team_permission` / `is_team_path_allowed` 一致：

    - 空间所有者恒为 `write`（所有者不会被目录授权降级）；
    - **平台管理员也是 `write`**：管理员的 `is_team_path_allowed` 恒为 True、能读写整片
      `data/team`，预览里若显示 `null`，抽屉与实际能力对不上，等于在骗管理员；
    - 其余按「最深前缀说了算」算，未覆盖的路径为 `null`（不是 `"read"`）。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)
    target = _normalize_rel(rel_path)

    rows = (
        await db.execute(
            select(FsShareGrant).where(FsShareGrant.space_id == space_id)
        )
    ).scalars().all()
    covering = [row for row in rows if rel_path_covers(row.rel_path, target)]
    names = await _resolve_target_names(db, covering)
    chain = [
        EffectiveEntry(
            target_type=row.target_type, target_id=int(row.target_id),
            permission=row.permission, include_children=bool(row.include_children),
            rel_path=row.rel_path,
            inherited=row.rel_path != target,
            target_name=names.get((row.target_type, int(row.target_id))),
        )
        for row in covering
    ]
    chain.sort(key=lambda item: (len(item.rel_path), item.rel_path))

    # 刻意用 `build_acl_snapshot` 而不是路由级依赖里已经水合的 `user_info["fs_acl"]`：
    # 那份可能来自 Redis（TTL 60s），且 `replace_grants` 只主动失效了空间所有者与
    # 被授权的个人，**平台管理员**的缓存没动——管理员打开预览就会看到改之前的链。
    # 这里回源算一次，预览与「刚才那次保存」严格一致；预览是低频操作，多一次查询可接受。
    snapshot = await build_acl_snapshot(db, user_info)
    entry = (snapshot.get("spaces") or {}).get(space_id) or {}
    # 快照里就是「前缀 → 权限」一份，直接交给 effective_permission（最深前缀说了算）。
    # 所有者例外：恒为 write，与 `fs_access._team_permission` 同口径——两处口径不一致时，
    # 抽屉里会显示「只读」而实际能写，用户会以为权限没生效。
    my = (
        "write"
        if entry.get("owner") or is_fs_admin(user_info)
        else effective_permission(entry.get("prefixes") or {}, target)
    )
    return StandardResponse(data=EffectiveResponse(rel_path=target, my_permission=my, chain=chain))
