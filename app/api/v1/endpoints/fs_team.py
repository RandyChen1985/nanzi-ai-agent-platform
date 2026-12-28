"""团队空间与目录级授权的接口。

命名刻意与 `fs.py` 分开：那个文件已 2781 行，团队空间的授权语义（谁能改授权、继承来源、
生效预览）与普通文件操作不是一回事，混在一起以后没人敢改。
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
import functools
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Literal, Optional
from weakref import WeakKeyDictionary

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select, update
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
from app.models.permission import Role, UserRoleRelation
from app.models.user import USER_STATUS_ENABLED, User
from app.schemas.response import StandardResponse
from app.services.fs_share_access import (
    build_acl_snapshot,
    invalidate_acl_snapshot,
    invalidate_user_acl_snapshots,
)
from app.services.fs_share_policy import (
    dept_path_covers,
    effective_permission,
    normalize_rel_path,
    rel_path_covers_exact,
)
from app.api.v1.endpoints.fs import hydrate_fs_acl
from app.services.workbench_team_recent_service import collect_recent_team_files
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
    #: 0=停用 1=启用。**只有平台管理员会拿到 0 的条目**：停用空间要从成员视图里彻底消失，
    #: 但管理员必须能找到它并重新启用，否则一次 `PATCH status=0` 就让空间「人间蒸发」，
    #: 只能改库救（与软删除留 `.deleted/` 同一条理由）。
    status: int = 1
    #: 所有者展示名。为空时前端显示「已删除」占位——不要拿 id 冒充名字，
    #: 也不要因为查不到就整块不渲染（那会让用户以为空间没有负责人）。
    owner_user_name: Optional[str] = None
    #: 能否变更所有者（仅平台管理员）。所有者自己也不行：转授权是越权授予内容权限的入口。
    can_assign_owner: bool = False
    #: 空间内是否存在**任意**可写位置（owner / 管理员 / 任一 write 前缀）。
    #:
    #: 与 `my_permission` 是两个口径：后者是「空间根」的权限，根上只读但某个子目录
    #: 可写是常见配置。判断「能不能往这个空间写文件」必须用本字段——只看根权限会
    #: 把这类空间误判成不可写，用户就永远无法把文件复制进去。
    can_write: bool = False
    # 当前用户在**空间根**的权限。`None` 表示「根上没授权，只有某些子目录被授权」：
    # 前端据此显示中性的「权限未知」，绝不回落成 `"read"`——把「只在 docs 可读」
    # 写成「整个空间只读」会误导用户以为别处也能看。
    my_permission: Optional[str] = None
    is_owner: bool = False
    #: 能否管理该空间的授权/改名/删除：owner 或平台管理员。
    #: 前端据此渲染入口，不再自己猜角色（管理员在别人的空间里也要有兜底入口）。
    can_manage: bool = False
    member_count: int = 0
    #: 空间磁盘用量与文件数（不含 `.trash` 等点开头目录）。
    usage_bytes: int = 0
    file_count: int = 0
    #: 空间创建时间（ISO 字符串，前端按本地时区格式化）。老数据可能为空。
    #:
    #: 列表里带上它是为了让树上的每一行能显示「谁 · 多久前建的」——这个判断
    #: （「这是谁的地盘」）原来要展开属性面板才看得到，而它恰恰是决定要不要往里
    #: 放文件的第一步。字段本来就在模型上（属性面板接口早就在返回），不涉及迁移。
    created_at: Optional[str] = None


class SpaceListResponse(BaseModel):
    spaces: List[SpaceItem]


class TeamRecentItem(BaseModel):
    space_id: str
    space_name: str
    name: str
    ref: str
    rel_path: str
    modified_at: str


class TeamRecentSpaceItem(BaseModel):
    id: str
    name: str
    member_count: int = 0
    recent_count: int = 0


class TeamRecentResponse(BaseModel):
    spaces: List[TeamRecentSpaceItem] = Field(default_factory=list)
    items: List[TeamRecentItem] = Field(default_factory=list)
    total: int = 0
    truncated: bool = False
    days: int = 7


class SpaceOverviewStats(BaseModel):
    """属性面板的统计块。`truncated=True` 表示扫到上限就停了，数字是下限不是准确值。"""

    files: int = 0
    dirs: int = 0
    usage_bytes: int = 0
    #: 授权对象数（按 `(target_type, target_id)` 去重；同一个人被授了多个目录只算一个）
    grant_targets: int = 0
    truncated: bool = False


class SpaceOverviewGrant(BaseModel):
    target_type: Literal["user", "dept", "role"]
    target_id: int
    target_name: Optional[str] = None
    permission: Literal["read", "write"] = "read"
    rel_path: str = ""
    include_children: bool = False


class SpaceOverview(BaseModel):
    """空间属性详情：归属、时间、统计、以及全空间授权汇总。"""

    id: str
    slug: str
    name: str
    description: Optional[str] = None
    status: int = 1
    owner_user_id: int
    owner_user_name: Optional[str] = None
    #: ISO 字符串（前端自己按本地时区格式化）；老数据可能为空
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    stats: SpaceOverviewStats
    grants: List[SpaceOverviewGrant]


def _iso_or_none(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        return value.isoformat(timespec="seconds")
    except (AttributeError, TypeError):
        return None


def _slugify(name: str) -> str:
    lowered = name.strip().lower()
    ascii_part = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if len(ascii_part) >= 2:
        return ascii_part[:48]
    # 纯中文名转不出 ascii：落到 space-<8位>，避免出现空的或纯非 ascii 目录名
    return f"space-{uuid.uuid4().hex[:8]}"


def _space_dir(slug: str) -> str:
    return os.path.join(get_team_root(), slug)


def _extract_tombstone_epoch(tombstone_slug: str | None) -> Optional[str]:
    """从墓碑 slug（`<prefix>~d<epoch><6位hex>` 或旧版 `<prefix>~d<epoch>`）解析时间戳 epoch。"""
    raw = str(tombstone_slug or "")
    if DELETED_SLUG_MARKER not in raw:
        return None
    suffix = raw.split(DELETED_SLUG_MARKER, 1)[1]
    if not suffix:
        return None
    if len(suffix) > 6 and suffix[:-6].isdigit() and re.fullmatch(r"[0-9a-f]{6}", suffix[-6:]):
        return suffix[:-6]
    if suffix.isdigit():
        return suffix
    return None


def _full_slug_from_deleted_dir(slug: str, tombstone_slug: str | None = None) -> str:
    """从 `<data>/team/.deleted/<slug>-<epoch>` 里还原**完整** slug。

    墓碑行里的 slug 是截断过的（`slug[:34]~d<epoch><hex>`，受列宽限制），而目录名保留
    了完整 slug。结合墓碑中的 `epoch` 匹配 `^(.+)-(\d{9,12})(?:-\d+)?$`：
    - 当截断前段 `len(slug) < 34` 时，说明原 slug 未截断，严格要求 `candidate == slug`；
    - 当 `len(slug) >= 34` 时，**优先精确匹配** `candidate == slug`（避免恰好 34 字符的
      未截断 slug 被串成更长的同前缀目录），未命中精确值时再按前缀 `candidate.startswith(slug)` 找回；
    - 对精确 `epoch` 未命中的历史跨秒软删目录，允许 `abs(found_epoch - epoch) <= 2` 秒窗口兜底。
    """
    if not slug:
        return slug
    deleted_root = os.path.join(os.path.dirname(_space_dir(slug)), DELETED_DIR_NAME)
    try:
        entries = os.listdir(deleted_root)
    except OSError:
        return slug

    entry_pattern = re.compile(r"^(.+)-(\d{9,12})(?:-\d+)?$")
    parsed_entries: list[tuple[str, int]] = []
    for entry in entries:
        match = entry_pattern.fullmatch(entry)
        if not match:
            continue
        parsed_entries.append((match.group(1), int(match.group(2))))

    epoch_str = _extract_tombstone_epoch(tombstone_slug)
    target_epoch = int(epoch_str) if epoch_str and epoch_str.isdigit() else None
    truncated = len(slug) >= 34

    def _pick(max_delta: Optional[int]) -> str:
        # 优先寻找精确匹配 `candidate == slug`，且时间差最小
        exact_hits: list[tuple[int, str]] = []
        prefix_hits: list[tuple[int, int, str]] = []
        for candidate, found_epoch in parsed_entries:
            if target_epoch is not None and max_delta is not None:
                delta = abs(found_epoch - target_epoch)
                if delta > max_delta:
                    continue
            else:
                delta = 0
            if candidate == slug:
                exact_hits.append((delta, candidate))
            elif truncated and candidate.startswith(slug):
                prefix_hits.append((delta, -len(candidate), candidate))
        if exact_hits:
            exact_hits.sort(key=lambda item: item[0])
            return exact_hits[0][1]
        if prefix_hits:
            prefix_hits.sort(key=lambda item: (item[0], item[1]))
            return prefix_hits[0][2]
        return ""

    if target_epoch is not None:
        # 1. 优先精确秒匹配；2. 未命中时以 ±2 秒窗口兜底历史跨秒软删目录
        return _pick(0) or _pick(2) or slug
    return _pick(None) or slug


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
        # 不回显 `directory`：部署绝对路径不该出现在响应里（与 §13 把主机信息赶出
        # 地址栏同一个口径），详细原因只进日志。
        logger.warning("[fs_team] 读取空间目录失败: %s", directory, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="无法读取空间目录的内容，已中止创建。",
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


async def _load_space(
    db: AsyncSession,
    space_id: str,
    *,
    for_update: bool = False,
    allow_deleted: bool = False,
) -> FsShareSpace:
    """读空间行；写路径用 `for_update=True` 锁住这一行，串行化「改授权 / 停用 / 删除」。

    `PUT /grants` 是「DELETE 该目录旧名单 + INSERT 新名单」两步：两个并发保存若都不锁，
    后提交者的 DELETE 可能先跑，先提交者的 INSERT 随后落地，最终变成两者并集——被撤掉的
    授权会「复活」。行锁让同一空间的授权写入排队。
    """
    stmt = select(FsShareSpace).where(FsShareSpace.id == space_id)
    if for_update:
        stmt = stmt.with_for_update()
    space = (await db.execute(stmt)).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail="空间不存在。")
    # 软删除后 slug 被改写为 `<slug>~d<epoch>` 释放唯一键：这种空间只剩一行墓碑，
    # 目录已经搬进 `.deleted/`。任何写操作（改名/改授权/再删）都必须当它不存在，
    # 否则会出现「改一个已删空间的授权」「给它重建目录」这类幽灵操作（review P2#1）。
    if not allow_deleted and DELETED_SLUG_MARKER in str(space.slug or ""):
        # 软删的墓碑行：目录已搬进 `.deleted/`，对它做任何写操作都按「不存在」处理。
        # 文案里保留「已被移除」这个关键词，前端与用例据此给出可行动的提示。
        raise HTTPException(status_code=404, detail="空间不存在或已被移除。")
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
    *,
    member_count: int = 0,
    usage_bytes: int = 0,
    file_count: int = 0,
    owner_user_name: Optional[str] = None,
) -> SpaceItem:
    """把空间行 + 快照条目拼成接口返回项（列表 / 创建 / 改名共用同一口径）。

    `member_count` / `usage_bytes` / `file_count` 由列表接口批量算好后传入：
    创建与改名只回单个空间，前端随后会重拉列表，没必要为一次响应再扫全空间。
    """
    is_owner = int(space.owner_user_id or 0) == _uid(user_info)
    is_admin = is_fs_admin(user_info)
    space_status = int(space.status if space.status is not None else SPACE_STATUS_ENABLED)
    # 停用空间：快照只取启用中的空间，因此**任何成员（含所有者）**访问其内容都会 403。
    # 展示层若仍报 read/write，抽屉会显示「可写」而点进去立刻报错——这里统一给 None，
    # 权限信息改由 `status=0` 与 `can_manage` 表达（前端据此显示「已停用」并禁用点击）。
    accessible = is_admin or space_status == SPACE_STATUS_ENABLED
    permission = (
        # 平台管理员：UI 里要能进任何空间做「兜底管理」，与 `is_team_path_allowed` 的
        # 管理员分支同口径（管理员恒可读写全部团队路径）。
        "write"
        if is_admin
        else (_space_root_permission(entry, is_owner=is_owner) if accessible else None)
    )
    # 「空间内有没有可写的地方」——与根权限分开算（见 SpaceItem.can_write 注释）
    prefixes = entry.get("prefixes") or {}
    can_write = bool(
        accessible
        and (
            is_admin
            or is_owner
            or bool(entry.get("owner"))
            or any(str(value) == "write" for value in prefixes.values())
        )
    )
    return SpaceItem(
        id=space.id,
        slug=space.slug,
        name=space.name,
        description=space.description,
        owner_user_id=int(space.owner_user_id or 0),
        status=int(space.status if space.status is not None else SPACE_STATUS_ENABLED),
        owner_user_name=owner_user_name,
        can_assign_owner=is_admin,
        can_write=can_write,
        my_permission=permission,
        is_owner=is_owner,
        can_manage=is_owner or is_admin,
        member_count=member_count,
        usage_bytes=usage_bytes,
        file_count=file_count,
        created_at=_iso_or_none(getattr(space, "created_at", None)),
    )


async def _owner_names(db: AsyncSession, spaces: list[FsShareSpace]) -> dict[int, str]:
    """批量取所有者展示名（`id → 真名/账号名`），禁止逐行查。

    所有者被删除或 id 为 0（无主）时不会出现在结果里，前端显示「未指派 / 已删除」占位。
    """
    owner_ids = {
        int(space.owner_user_id)
        for space in spaces
        if space.owner_user_id and int(space.owner_user_id) > 0
    }
    if not owner_ids:
        return {}
    rows = (
        await db.execute(
            select(User.id, User.user_name, User.real_name).where(User.id.in_(owner_ids))
        )
    ).all()
    names: dict[int, str] = {}
    for uid, user_name, real_name in rows:
        # 与授权候选同口径：优先真名，没填真名的老账号回落账号名
        names[int(uid)] = str(real_name or user_name or "").strip() or f"用户#{int(uid)}"
    return names


async def _space_member_counts(
    db: AsyncSession, spaces: list[FsShareSpace]
) -> dict[str, int]:
    """每个空间的有效成员数（owner + 被 user / dept / role 授权命中的去重用户）。

    一次性把部门树、部门成员、角色成员读进内存再聚合：按空间逐条查会变成 N+1。
    成员数只用于展示，不参与鉴权；列表是低频接口，这点全表读可接受。
    """
    if not spaces:
        return {}
    space_ids = [space.id for space in spaces]
    grants = (
        await db.execute(select(FsShareGrant).where(FsShareGrant.space_id.in_(space_ids)))
    ).scalars().all()
    members: dict[str, set[int]] = {
        space.id: ({int(space.owner_user_id)} if space.owner_user_id else set())
        for space in spaces
    }
    direct_user_ids: set[int] = {
        int(space.owner_user_id)
        for space in spaces
        if space.owner_user_id and int(space.owner_user_id) > 0
    }
    for grant in grants:
        if grant.target_type == "user":
            direct_user_ids.add(int(grant.target_id))

    # 排除已停用账号（兼容测试只建 grant 不建 User 行的场景：只把库里明确停用的排除）。
    disabled_user_ids: set[int] = set()
    if direct_user_ids:
        disabled_user_ids = {
            int(uid)
            for uid in (
                await db.execute(
                    select(User.id).where(
                        User.id.in_(list(direct_user_ids)),
                        User.status != USER_STATUS_ENABLED,
                    )
                )
            ).scalars().all()
        }

    if not grants:
        return {sid: len(uids - disabled_user_ids) for sid, uids in members.items()}

    dept_ids = {int(g.target_id) for g in grants if g.target_type == "dept"}
    role_ids = {int(g.target_id) for g in grants if g.target_type == "role"}

    dept_path: dict[int, str] = {}
    users_by_dept: dict[int, set[int]] = {}
    if dept_ids:
        # 只统计**启用**部门：停用部门的成员在鉴权层已经命不中，算进人数会让
        # 「成员数」与「实际能进来的人数」对不上（review P2#4）。
        dept_path = {
            int(dept_id): str(path or "")
            for dept_id, path in (
                await db.execute(
                    select(Department.id, Department.path).where(
                        Department.status == DEPARTMENT_STATUS_ENABLED
                    )
                )
            ).all()
        }
        # 停用账号同样不计入：否则「给整个部门授权」会显示成员数含离职人员。
        for uid, dept_id in (
            await db.execute(
                select(UserDepartment.user_id, UserDepartment.dept_id)
                .join(User, User.id == UserDepartment.user_id)
                .where(User.status == USER_STATUS_ENABLED)
            )
        ).all():
            users_by_dept.setdefault(int(dept_id), set()).add(int(uid))

    role_users: dict[int, set[int]] = {}
    if role_ids:
        # 只取本次授权涉及的角色的关系，且只要启用账号：全表读 + 不过滤停用用户，
        # 会让成员数虚高（与鉴权口径不一致）。
        for role_id, uid in (
            await db.execute(
                select(UserRoleRelation.role_id, UserRoleRelation.user_id)
                .join(User, User.id == UserRoleRelation.user_id)
                .where(
                    UserRoleRelation.role_id.in_(list(role_ids)),
                    User.status == USER_STATUS_ENABLED,
                )
            )
        ).all():
            role_users.setdefault(int(role_id), set()).add(int(uid))

    for grant in grants:
        bucket = members.get(grant.space_id)
        if bucket is None:
            continue
        if grant.target_type == "user":
            bucket.add(int(grant.target_id))
        elif grant.target_type == "role":
            bucket |= role_users.get(int(grant.target_id), set())
        elif grant.target_type == "dept":
            target_path = dept_path.get(int(grant.target_id))
            if target_path is None:
                # 部门已停用或不存在（`dept_path` 只含启用部门）：无论是否含子部门均不计入成员数。
                continue
            if grant.include_children:
                # 判定层用的是 `dept_path_covers()`（两侧都做 `normalize_dept_path`），
                # 这里若退回裸 `startswith`，历史行 `/1/7`（缺尾斜杠）会把 `/1/70/`
                # 也算进来，成员数就会比实际权限大——两个数字对不上时用户会怀疑授权没生效。
                for dept_id, path in dept_path.items():
                    if dept_path_covers(target_path, path):
                        bucket |= users_by_dept.get(dept_id, set())
            else:
                bucket |= users_by_dept.get(int(grant.target_id), set())
    return {sid: len(uids - disabled_user_ids) for sid, uids in members.items()}


#: 属性详情里递归统计的条目上限。
#:
#: `os.walk` 没有可中断的超时；一个几十万文件的共享盘能让这个接口跑成分钟级，
#: 而属性面板只是「看一眼大概多少」。所以到上限就停，并如实告诉前端「已截断」，
#: 而不是让用户等一个永远转不完的圈。
MAX_OVERVIEW_SCAN_ENTRIES = 20000


def _compute_team_space_usage_sync(directory: str) -> tuple[int, int]:
    """空间用量与文件数（跳过 `.trash` / `.deleted` 等点开头目录，与个人用量口径一致）。"""
    total_bytes, file_count, _dir_count, _truncated = _scan_team_space_sync(directory)
    return total_bytes, file_count


def _scan_team_space_sync(directory: str) -> tuple[int, int, int, bool]:
    """统计用量 / 文件数 / 目录数。

    返回 `(bytes, files, dirs, truncated)`。点开头的目录（`.trash`、`.deleted`）整支跳过：
    回收站里的东西不该算进「这个空间占了多少」。
    """
    total_bytes = 0
    file_count = 0
    dir_count = 0
    scanned = 0
    truncated = False
    if not os.path.isdir(directory):
        return 0, 0, 0, False
    for root, dirs, files in os.walk(directory, followlinks=False):
        dirs[:] = [name for name in dirs if not name.startswith(".")]
        visible_files = [name for name in files if not name.startswith(".")]
        dir_count += len(dirs)
        scanned += len(dirs) + len(visible_files)
        for name in visible_files:
            try:
                total_bytes += os.path.getsize(os.path.join(root, name))
                file_count += 1
            except OSError:
                continue
        if scanned >= MAX_OVERVIEW_SCAN_ENTRIES:
            truncated = True
            break
    return total_bytes, file_count, dir_count, truncated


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
    # 新建空间只影响创建者本人，精确失效创建者缓存，避免普通用户建空间触发全平台 ACL 雪崩。
    await invalidate_user_acl_snapshots([_uid(user_info)])

    # 刚建的空间由当前用户独占：直接按「所有者」口径返回，不走快照（缓存刚被失效）。
    return StandardResponse(data=_space_item(space, {"owner": True}, user_info, member_count=1))


@router.get("/team-spaces", response_model=StandardResponse[SpaceListResponse])
async def list_spaces(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
    include_usage: bool = Query(default=True, include_in_schema=False),
):
    """返回当前用户**有权限**的空间：没授权的空间不出现，不是显示成不可点。

    平台管理员例外：`is_fs_admin` 恒返回**全部空间**（含已停用，`my_permission="write"`，
    `is_owner` 仍按真实 owner 算）。否则管理员在 UI 里看不到任何自己未参与的空间，
    「管理员兜底管理」就等于不存在——未授权空间里的授权、回收站都没人能给成员救。
    已停用的空间也要给管理员看到：停用后快照里没有它，成员视图里彻底消失，
    没有这条兜底，一次误停用就只能改库恢复。
    """
    from app.services.fs_share_access import hydrate_acl_snapshot

    snapshot = await hydrate_acl_snapshot(db, user_info)
    spaces_acl = snapshot.get("spaces") or {}
    is_admin = is_fs_admin(user_info)
    # 这里**不能**「快照为空就直接返回空列表」：所有者自己的空间若被停用，快照里就没有它，
    # 一旦短路，所有者连自己停用的空间都看不到、更没法重新启用。多一次带索引的查询换取
    # 这条可恢复性，值得。
    # 软删除过滤对**所有人**统一生效（含管理员）：墓碑行只剩一行记录，目录已在 `.deleted/`，
    # 列出来点进去是「目录已移除」，只会误导管理员以为空间还在（review P2#1）。
    conditions = [FsShareSpace.slug.not_like(f"%{DELETED_SLUG_MARKER}%")]
    if not is_admin:
        # 普通用户：启用中且被授权；**外加自己是所有者的（含已停用）**。
        # 少了后半条，所有者点一次「停用」就把自己的空间从界面彻底弄丢：快照只含启用
        # 空间，`is_owner` 分支也就走不到，只能找平台管理员救——而停用本是他自己的操作，
        # 恢复入口不该比操作入口更难找。
        conditions.append(
            and_(
                or_(
                    and_(
                        FsShareSpace.status == SPACE_STATUS_ENABLED,
                        FsShareSpace.id.in_(list(spaces_acl)),
                    ),
                    # 自己停用的空间：内容不可访问，但要留着恢复入口
                    FsShareSpace.owner_user_id == _uid(user_info),
                ),
            )
        )
    rows = (await db.execute(select(FsShareSpace).where(*conditions))).scalars().all()

    member_counts = await _space_member_counts(db, rows)
    names = await _owner_names(db, rows)
    items: list[SpaceItem] = []
    for space in rows:
        # 用量要遍历磁盘，放线程池避免阻塞事件循环；空间数通常个位数，列表是低频接口。
        # 工作台「团队空间最近更新」只需要空间元信息，传 include_usage=false 避免
        # 先全量遍历一遍目录、随后又为最近更新遍历第二遍。
        usage_bytes, file_count = (0, 0)
        if include_usage:
            usage_bytes, file_count = await asyncio.to_thread(
                _compute_team_space_usage_sync, _space_dir(space.slug)
            )
        items.append(
            _space_item(
                space,
                spaces_acl.get(space.id) or {},
                user_info,
                member_count=member_counts.get(space.id, 0),
                usage_bytes=usage_bytes,
                file_count=file_count,
                owner_user_name=names.get(int(space.owner_user_id or 0)),
            )
        )
    items.sort(key=lambda item: item.name)
    return StandardResponse(data=SpaceListResponse(spaces=items))


_TEAM_RECENT_EXECUTOR = ThreadPoolExecutor(
    max_workers=4,
    thread_name_prefix="team-recent",
)
_TEAM_RECENT_CACHE_TTL_SECONDS = 15.0
_TEAM_RECENT_CACHE_MAX_ENTRIES = 512
_TEAM_RECENT_MAX_CACHE_ENTRIES_PER_USER = 24
_TEAM_RECENT_CACHE: OrderedDict[tuple[Any, ...], tuple[float, TeamRecentResponse]] = OrderedDict()
_TEAM_RECENT_CACHE_LOCK = threading.Lock()

_TEAM_RECENT_RATE_LIMIT_WINDOW_SECONDS = 60.0
_TEAM_RECENT_RATE_LIMIT_PER_USER = 60
_TEAM_RECENT_REFRESH_RATE_LIMIT_PER_USER = 10
_TEAM_RECENT_REFRESH_COOLDOWN_SECONDS = 1.0
_TEAM_RECENT_MAX_CONCURRENT_SCANS = 4
_TEAM_RECENT_SCAN_WAIT_TIMEOUT_SECONDS = 2.0
_TEAM_RECENT_RATE_LOCK = threading.Lock()
_TEAM_RECENT_REQUEST_WINDOWS: Dict[int, deque[float]] = {}
_TEAM_RECENT_REFRESH_WINDOWS: Dict[int, deque[float]] = {}
_TEAM_RECENT_LAST_REFRESH: Dict[int, float] = {}
_TEAM_RECENT_CONTROL_LOCK = threading.Lock()
_TEAM_RECENT_SCAN_SEMAPHORES: "WeakKeyDictionary[Any, asyncio.Semaphore]" = WeakKeyDictionary()
_TEAM_RECENT_INFLIGHT: "WeakKeyDictionary[Any, Dict[Any, asyncio.Task]]" = WeakKeyDictionary()


def clear_team_recent_cache() -> None:
    """清空团队空间最近更新短 TTL 内存缓存（供测试或空间变更后调用）。"""
    with _TEAM_RECENT_CACHE_LOCK:
        _TEAM_RECENT_CACHE.clear()
    with _TEAM_RECENT_RATE_LOCK:
        _TEAM_RECENT_REQUEST_WINDOWS.clear()
        _TEAM_RECENT_REFRESH_WINDOWS.clear()
        _TEAM_RECENT_LAST_REFRESH.clear()


def _team_recent_rate_limit_error(user_id: int, *, refresh: bool) -> Optional[str]:
    now = time.monotonic()
    with _TEAM_RECENT_RATE_LOCK:
        normal = _TEAM_RECENT_REQUEST_WINDOWS.setdefault(int(user_id), deque())
        while normal and normal[0] <= now - _TEAM_RECENT_RATE_LIMIT_WINDOW_SECONDS:
            normal.popleft()
        if len(normal) >= _TEAM_RECENT_RATE_LIMIT_PER_USER:
            return "too_many_requests"
        refresh_window = _TEAM_RECENT_REFRESH_WINDOWS.setdefault(int(user_id), deque())
        while refresh_window and refresh_window[0] <= now - _TEAM_RECENT_RATE_LIMIT_WINDOW_SECONDS:
            refresh_window.popleft()
        if refresh:
            last_refresh = _TEAM_RECENT_LAST_REFRESH.get(int(user_id))
            if (
                last_refresh is not None
                and now - last_refresh < _TEAM_RECENT_REFRESH_COOLDOWN_SECONDS
            ):
                return "refresh_cooldown"
            if len(refresh_window) >= _TEAM_RECENT_REFRESH_RATE_LIMIT_PER_USER:
                return "too_many_refreshes"
        normal.append(now)
        if refresh:
            refresh_window.append(now)
            _TEAM_RECENT_LAST_REFRESH[int(user_id)] = now
        if len(_TEAM_RECENT_REQUEST_WINDOWS) > 4096:
            cutoff = now - _TEAM_RECENT_RATE_LIMIT_WINDOW_SECONDS
            for uid, window in list(_TEAM_RECENT_REQUEST_WINDOWS.items()):
                if not window or window[-1] <= cutoff:
                    _TEAM_RECENT_REQUEST_WINDOWS.pop(uid, None)
                    _TEAM_RECENT_REFRESH_WINDOWS.pop(uid, None)
                    _TEAM_RECENT_LAST_REFRESH.pop(uid, None)
    return None


def _enforce_team_recent_rate_limit(user_id: int, *, refresh: bool) -> None:
    error = _team_recent_rate_limit_error(user_id, refresh=refresh)
    if error == "refresh_cooldown":
        raise HTTPException(
            status_code=429,
            detail="团队最近更新刷新过于频繁，请稍后再试",
        )
    if error:
        raise HTTPException(
            status_code=429,
            detail="团队最近更新请求过于频繁，请稍后再试",
        )


def _build_team_recent_cache_key(
    *,
    user_info: Dict[str, Any],
    spaces: list[dict[str, Any]],
    days: int,
    limit: int,
    space_id: Optional[str],
    keyword: Optional[str],
) -> tuple[Any, ...]:
    spaces_acl = (user_info.get("fs_acl") or {}).get("spaces") or {}
    space_sig = tuple(
        (
            str(sp["id"]),
            str(sp["slug"]),
            str(sp["name"]),
            int(sp.get("status", SPACE_STATUS_ENABLED)),
            int(sp.get("member_count", 0)),
            bool((spaces_acl.get(sp["id"]) or {}).get("owner", False)),
            tuple(
                sorted(
                    (str(k), str(v))
                    for k, v in ((spaces_acl.get(sp["id"]) or {}).get("prefixes") or {}).items()
                )
            ),
        )
        for sp in spaces
    )
    return (
        _uid(user_info),
        bool(is_fs_admin(user_info)),
        str(user_info.get("role") or ""),
        space_sig,
        int(days),
        int(limit),
        str(space_id or "").strip(),
        str(keyword or "").strip().casefold(),
    )


def _get_cached_team_recent(cache_key: tuple[Any, ...]) -> Optional[TeamRecentResponse]:
    now = time.monotonic()
    with _TEAM_RECENT_CACHE_LOCK:
        entry = _TEAM_RECENT_CACHE.get(cache_key)
        if entry is None:
            return None
        expires_at, response = entry
        if expires_at <= now:
            _TEAM_RECENT_CACHE.pop(cache_key, None)
            return None
        _TEAM_RECENT_CACHE.move_to_end(cache_key)
        return response.model_copy(deep=True)


def _set_cached_team_recent(
    cache_key: tuple[Any, ...], response: TeamRecentResponse
) -> None:
    now = time.monotonic()
    expires_at = now + _TEAM_RECENT_CACHE_TTL_SECONDS
    with _TEAM_RECENT_CACHE_LOCK:
        expired_keys = [
            key for key, (exp, _) in _TEAM_RECENT_CACHE.items() if exp <= now
        ]
        for key in expired_keys:
            _TEAM_RECENT_CACHE.pop(key, None)
        cache_user_id = cache_key[0] if cache_key else None
        if cache_user_id is not None and cache_key not in _TEAM_RECENT_CACHE:
            user_keys = [
                key for key in _TEAM_RECENT_CACHE if key and key[0] == cache_user_id
            ]
            overflow = len(user_keys) - _TEAM_RECENT_MAX_CACHE_ENTRIES_PER_USER + 1
            for key in user_keys[: max(0, overflow)]:
                _TEAM_RECENT_CACHE.pop(key, None)
        _TEAM_RECENT_CACHE[cache_key] = (expires_at, response.model_copy(deep=True))
        _TEAM_RECENT_CACHE.move_to_end(cache_key)
        while len(_TEAM_RECENT_CACHE) > _TEAM_RECENT_CACHE_MAX_ENTRIES:
            _TEAM_RECENT_CACHE.popitem(last=False)


def _team_recent_scan_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    with _TEAM_RECENT_CONTROL_LOCK:
        semaphore = _TEAM_RECENT_SCAN_SEMAPHORES.get(loop)
        if semaphore is None:
            semaphore = asyncio.Semaphore(_TEAM_RECENT_MAX_CONCURRENT_SCANS)
            _TEAM_RECENT_SCAN_SEMAPHORES[loop] = semaphore
        return semaphore


def _team_recent_inflight_for_loop() -> Dict[Any, asyncio.Task]:
    loop = asyncio.get_running_loop()
    with _TEAM_RECENT_CONTROL_LOCK:
        inflight = _TEAM_RECENT_INFLIGHT.get(loop)
        if inflight is None:
            inflight = {}
            _TEAM_RECENT_INFLIGHT[loop] = inflight
        return inflight


async def _run_team_recent_scan(
    scan_spaces: list[dict[str, Any]],
    *,
    user_info: Dict[str, Any],
    days: int,
    limit: int,
    space_id: Optional[str],
    keyword: Optional[str],
):
    semaphore = _team_recent_scan_semaphore()
    try:
        await asyncio.wait_for(
            semaphore.acquire(),
            timeout=_TEAM_RECENT_SCAN_WAIT_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=503,
            detail="团队最近更新查询繁忙，请稍后重试",
        ) from None
    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            _TEAM_RECENT_EXECUTOR,
            functools.partial(
                collect_recent_team_files,
                scan_spaces,
                user_info=user_info,
                days=days,
                limit=limit,
                space_id=space_id,
                keyword=keyword,
            ),
        )
    finally:
        semaphore.release()


async def _run_single_flight_team_recent(
    flight_key: Any,
    coro_factory,
):
    loop = asyncio.get_running_loop()
    inflight = _team_recent_inflight_for_loop()
    task = inflight.get(flight_key)
    if task is None or task.done():
        task = loop.create_task(coro_factory())
        inflight[flight_key] = task

        def _cleanup(done_task: asyncio.Task) -> None:
            try:
                done_task.exception()
            except (asyncio.CancelledError, Exception):
                pass
            with _TEAM_RECENT_CONTROL_LOCK:
                current = _TEAM_RECENT_INFLIGHT.get(loop)
                if current is not None and current.get(flight_key) is done_task:
                    current.pop(flight_key, None)

        task.add_done_callback(_cleanup)
    return await asyncio.shield(task)


async def _load_recent_accessible_spaces(
    db: AsyncSession,
    user_info: Dict[str, Any],
) -> list[dict[str, Any]]:
    """轻量查询当前用户可见且处于启用状态的团队空间与成员数。

    相比 ``list_spaces``：不查 ``owner_user_name``、不查询停用空间也不统计停用空间成员数、
    不做磁盘用量扫描，专供「团队空间最近更新」在开始文件扫描前快速完成 DB 读取。
    """
    from app.services.fs_share_access import hydrate_acl_snapshot

    snapshot = await hydrate_acl_snapshot(db, user_info)
    spaces_acl = snapshot.get("spaces") or {}
    is_admin = is_fs_admin(user_info)
    if not is_admin and not spaces_acl:
        return []

    conditions = [
        FsShareSpace.status == SPACE_STATUS_ENABLED,
        FsShareSpace.slug.not_like(f"%{DELETED_SLUG_MARKER}%"),
    ]
    if not is_admin:
        conditions.append(FsShareSpace.id.in_(list(spaces_acl)))

    rows = (await db.execute(select(FsShareSpace).where(*conditions))).scalars().all()
    if not rows:
        return []

    member_counts = await _space_member_counts(db, rows)
    spaces = [
        {
            "id": space.id,
            "name": space.name,
            "slug": space.slug,
            "status": int(space.status if space.status is not None else SPACE_STATUS_ENABLED),
            "member_count": int(member_counts.get(space.id, 0)),
        }
        for space in rows
    ]
    spaces.sort(key=lambda item: item["name"])
    return spaces


@router.get(
    "/team-spaces/recent",
    response_model=StandardResponse[TeamRecentResponse],
    summary="团队空间最近更新的文件",
)
async def list_team_recent(
    limit: int = Query(20, ge=1, le=100),
    days: int = Query(7, ge=1, le=90),
    space_id: Optional[str] = Query(default=None, max_length=128),
    keyword: Optional[str] = Query(default=None, max_length=120),
    refresh: bool = Query(default=False, description="是否跳过短缓存强制重新扫描"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """返回当前用户可见团队空间里最近改动的文件（不新增表结构）。

    只做轻量 DB 查询（仅启用空间 + 成员数）并在磁盘扫描前释放只读事务连接，
    扫描提交到模块级有界专用线程池，并配合短 TTL 内存缓存降低高频刷新压力。
    ``space_id`` / ``keyword`` 在扫描后、全局 ``limit`` 之前过滤，``total`` 是
    两者的匹配数；``spaces[].recent_count`` 是关键词过滤后各空间的计数（不受
    ``space_id`` 影响），供空间筛选 chips 使用。传入 ``refresh=true`` 可跳过短
    缓存强制重新扫描并用最新结果刷新缓存。
    """
    force_refresh = refresh is True
    _enforce_team_recent_rate_limit(_uid(user_info), refresh=force_refresh)
    spaces = await _load_recent_accessible_spaces(db, user_info)
    # 磁盘扫描可能耗时较长，先结束只读事务将数据库连接归还连接池。
    rollback = getattr(db, "rollback", None)
    if callable(rollback):
        await rollback()

    cache_key = _build_team_recent_cache_key(
        user_info=user_info,
        spaces=spaces,
        days=days,
        limit=limit,
        space_id=space_id,
        keyword=keyword,
    )
    if not force_refresh:
        cached = _get_cached_team_recent(cache_key)
        if cached is not None:
            return StandardResponse(data=cached)

    if not spaces:
        empty_response = TeamRecentResponse(
            spaces=[],
            items=[],
            total=0,
            truncated=False,
            days=days,
        )
        _set_cached_team_recent(cache_key, empty_response)
        return StandardResponse(data=empty_response)

    scan_spaces = [
        {
            "id": space["id"],
            "name": space["name"],
            "slug": space["slug"],
            "status": space.get("status", SPACE_STATUS_ENABLED),
        }
        for space in spaces
    ]

    items, recent_counts, truncated, matched_total = await _run_single_flight_team_recent(
        (cache_key, force_refresh),
        lambda: _run_team_recent_scan(
            scan_spaces,
            user_info=user_info,
            days=days,
            limit=limit,
            space_id=space_id,
            keyword=keyword,
        ),
    )

    visible_spaces = [
        TeamRecentSpaceItem(
            id=space["id"],
            name=space["name"],
            member_count=int(space.get("member_count", 0)),
            recent_count=int(recent_counts.get(space["id"], 0)),
        )
        for space in spaces
        if int(space.get("status", SPACE_STATUS_ENABLED)) != 0
    ]
    response_data = TeamRecentResponse(
        spaces=visible_spaces,
        items=[TeamRecentItem(**item) for item in items],
        total=matched_total,
        truncated=truncated,
        days=days,
    )
    _set_cached_team_recent(cache_key, response_data)
    return StandardResponse(data=response_data)


class SpaceUpdateRequest(BaseModel):
    """改名 / 停用 / 指派所有者。**刻意不支持改 slug**：slug 是磁盘目录名，改名只能改展示名。"""

    name: Optional[str] = Field(None, min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=255)
    status: Optional[int] = Field(None, description="0=停用 1=启用")
    #: 指派新所有者。**仅平台管理员**可设。
    #:
    #: 存在理由：所有者账号被删除时空间会置为「无主」（`owner_user_id=0`，见
    #: `fs_share_access.detach_user_from_fs_shares`）。没有这个字段，无主空间就只能
    #: 靠改库救——管理员在界面上「能看不能管」，兜底等于不存在。
    owner_user_id: Optional[int] = Field(
        None, ge=0, description="指派空间所有者（平台管理员专用；0 表示置为无主）"
    )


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
    space = await _load_space(
        db, space_id, for_update=True, allow_deleted=is_fs_admin(user_info)
    )
    _assert_space_admin(space, user_info)

    # 先记住原所有者：指派/取消所有者时，旧 owner 的快照缓存必须一起失效，
    # 否则他还能在 60s 内继续以「所有者」身份管理这个空间。
    previous_owner_id = int(space.owner_user_id or 0)
    is_tombstone = DELETED_SLUG_MARKER in str(space.slug or "")
    if is_tombstone and body.status != 1:
        raise HTTPException(status_code=404, detail="空间不存在或已被移除。")

    # 所有字段校验必须在磁盘改名（os.rename）之前完成，避免校验失败留下磁盘与 DB 错位。
    cleaned_name: Optional[str] = None
    if body.name is not None:
        cleaned_name = body.name.strip()
        if not cleaned_name:
            raise HTTPException(status_code=400, detail="空间名称不能为空。")
    cleaned_description: Optional[str] = None
    has_description = body.description is not None
    if has_description:
        cleaned_description = body.description.strip() or None
    new_owner: Optional[int] = None
    if body.owner_user_id is not None:
        # 只有平台管理员能改所有者：空间所有者自己不能「拱手让出」权限后失联，
        # 也不能把空间转给一个自己随便挑的人（越权授予内容权限的入口）。
        if not is_fs_admin(user_info):
            raise HTTPException(status_code=403, detail="只有平台管理员可以变更空间所有者。")
        new_owner = int(body.owner_user_id)
        if new_owner > 0:
            target_user = (
                await db.execute(
                    select(User.id).where(
                        User.id == new_owner,
                        User.status == USER_STATUS_ENABLED,
                    )
                )
            ).scalar_one_or_none()
            if target_user is None:
                raise HTTPException(
                    status_code=400, detail="指定的所有者不存在或已停用。"
                )
    if body.status is not None and body.status not in (0, 1):
        raise HTTPException(status_code=400, detail="status 只能是 0（停用）或 1（启用）。")

    # 软删墓碑：目录已搬进 `.deleted/`，slug 也已被改写释放（`<slug>~d<epoch><hex>`）。
    # 平台管理员点「启用」应当拿到**可行动**的提示（去把目录移回来），且仅暴露相对路径。
    renamed_dir = False
    tombstone_dir = ""
    target_dir = ""
    original_slug = ""
    if is_tombstone:
        raw_prefix = str(space.slug).split(DELETED_SLUG_MARKER, 1)[0]
        original_slug = _full_slug_from_deleted_dir(raw_prefix, tombstone_slug=space.slug)
        tombstone_dir = _space_dir(space.slug)
        target_dir = _space_dir(original_slug)

        # 原 slug 是否已被**别的**空间占用：命中即拒，且任何情况下不动盘（review P0 复核）。
        owner_of_slug = (
            await db.execute(
                select(FsShareSpace.id).where(
                    FsShareSpace.slug == original_slug,
                    FsShareSpace.id != space.id,
                )
            )
        ).scalars().first()
        if owner_of_slug is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"原空间标识 {original_slug} 已被另一个空间占用，无法恢复。"
                    "请改用新的空间标识。"
                ),
            )

        if os.path.isdir(target_dir):
            pass
        elif os.path.isdir(tombstone_dir):
            if os.path.exists(target_dir):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"原空间目录 data/team/{original_slug} 已存在，无法恢复。"
                        "请先清理该目录或改用新的空间标识。"
                    ),
                )
            try:
                os.rename(tombstone_dir, target_dir)
                renamed_dir = True
            except OSError as exc:
                raise HTTPException(
                    status_code=500, detail=f"恢复空间目录失败: {exc}"
                ) from exc
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    "空间目录已被移除（软删除）。请先把目录移回 "
                    f"data/team/{original_slug} 再启用；也可以移回 data/team/{space.slug} 后由系统改名。"
                ),
            )
    elif body.status == 1 and not os.path.isdir(_space_dir(space.slug)):
        raise HTTPException(
            status_code=400,
            detail="空间目录已被移除（软删除），请先由管理员把目录移回 data/team/ 下再启用。",
        )

    def _rollback_renamed_dir() -> None:
        if renamed_dir and os.path.isdir(target_dir) and not os.path.isdir(tombstone_dir):
            try:
                os.rename(target_dir, tombstone_dir)
            except OSError:
                logger.error(
                    "[fs_team] 恢复失败后回滚目录名也失败，请人工处理: %s -> %s",
                    target_dir,
                    tombstone_dir,
                    exc_info=True,
                )

    try:
        if is_tombstone:
            space.slug = original_slug
        if cleaned_name is not None:
            space.name = cleaned_name
        if has_description:
            space.description = cleaned_description
        if new_owner is not None:
            space.owner_user_id = new_owner
        if body.status is not None:
            space.status = body.status

        await db.commit()
    except IntegrityError:
        await db.rollback()
        _rollback_renamed_dir()
        if is_tombstone:
            raise HTTPException(
                status_code=409,
                detail=f"原空间标识 {original_slug} 已被新空间占用，无法恢复。请改用新的空间标识。",
            ) from None
        raise
    except BaseException:
        await db.rollback()
        _rollback_renamed_dir()
        raise
    # 所有者恒失效；指派/取消所有者时新旧两任都要失效（旧 owner 的 owner 特权要立刻消失）。
    # 停用会影响其余成员，那些人的 id 算不出来（部门/角色），由全局版本号兜住。
    await invalidate_acl_snapshot(
        [_uid(user_info), int(space.owner_user_id or 0), previous_owner_id]
    )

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
#: 软删除时写进 slug 的标记（`<slug>~d<epoch>`）。它同时是「这个空间已被删除」的
#: 唯一持久标记（表里没有 deleted_at），列表过滤与幂等重删都依赖它。
DELETED_SLUG_MARKER = "~d"

CANDIDATE_USER_LIMIT = 20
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


def _unique_deleted_target(slug: str, *, stamp: Optional[int] = None) -> str:
    """`<slug>-<epoch>`；同一秒内同名目录已存在时追加序号，避免 rename 直接失败。

    正常路径不会撞名（slug 全局唯一，且软删除后原目录已不在），但手工把目录移回来、
    再删一次就可能撞；这里宁可多一个后缀，也不把一个可恢复的目录变成 500。

    撞到上限时抛 `OSError` 而不是 HTTPException：调用方用同一段「恢复 status」逻辑
    处理所有「目录没移成」的分支，不用为错误类型再分叉。
    """
    effective_stamp = int(stamp) if stamp is not None else int(time.time())
    root = _deleted_root()
    candidate = os.path.join(root, f"{slug}-{effective_stamp}")
    if not os.path.exists(candidate):
        return candidate
    for index in range(2, 100):
        candidate = os.path.join(root, f"{slug}-{effective_stamp}-{index}")
        if not os.path.exists(candidate):
            return candidate
    raise OSError("目标目录名已被占用（同名后缀已用满）")


def _extract_deleted_dir_epoch(target_path: str, slug: str) -> Optional[int]:
    """从软删除目标目录 `<slug>-<epoch>[-<index>]` 中提取精确时间戳，供墓碑 slug 复用。"""
    base_name = os.path.basename(str(target_path or ""))
    match = re.fullmatch(rf"{re.escape(slug)}-(\d+)(?:-\d+)?", base_name)
    if not match:
        return None
    return int(match.group(1))


def _path_depth(path: str | None) -> int:
    """物化路径层级数：`/1/2/` 是 2 层，`/15/` 是 1 层（与 DepartmentService 同口径）。"""
    return len([part for part in str(path or "").split("/") if part])


async def _release_space_slug(
    db: AsyncSession,
    space_id: str,
    slug: str,
    *,
    already_released: bool = False,
    deleted_epoch: Optional[int] = None,
) -> None:
    """目录移走之后释放 slug 唯一键占位。

    同秒删除多个同名空间、或 slug 长到必须截断时会撞 `slug` 唯一键；过去这里直接把
    `IntegrityError` 抛成 500，而目录其实已经删成功了。现在带随机后缀重试，
    连续失败只记日志——最坏情况是这个名字暂时不能复用，不影响已完成的删除。
    """
    if already_released:
        try:
            await db.execute(
                update(FsShareSpace)
                .where(FsShareSpace.id == space_id)
                .values(status=SPACE_STATUS_DISABLED)
            )
            await db.commit()
        except Exception:
            await db.rollback()
        return
    # 复用目录移动时的同一时间戳，避免两次独立 `time.time()` 跨秒导致墓碑与 `.deleted/` 目录名失配
    epoch = int(deleted_epoch) if deleted_epoch is not None else int(time.time())
    for _ in range(5):
        candidate = f"{slug[:34]}~d{epoch}{uuid.uuid4().hex[:6]}"
        try:
            await db.execute(
                update(FsShareSpace)
                .where(FsShareSpace.id == space_id)
                .values(slug=candidate, status=SPACE_STATUS_DISABLED)
            )
            await db.commit()
            return
        except IntegrityError:
            await db.rollback()
            logger.info("[fs_team] 释放 slug 撞唯一键，换后缀重试: %s", candidate)
        except Exception:
            await db.rollback()
            logger.warning("[fs_team] 释放 slug 失败，保留 ~d 占位: %s", slug, exc_info=True)
            return
    logger.warning("[fs_team] 空间 %s 的 slug 释放连续撞键，保留占位待人工处理", slug)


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
    space = await _load_space(db, space_id, for_update=True, allow_deleted=True)
    _assert_space_admin(space, user_info)

    space_pk = space.id
    # commit 之后对象仍可用（`expire_on_commit=False`），但仍先取出来：
    # 回滚 status 的那条分支里对象会被标记过期，之后读属性会触发隐式 IO。
    stored_slug = space.slug
    # 幂等删除：第二次进来时库里 slug 已带 `~d<epoch>` 释放后缀，对外仍返回原始 slug。
    slug = stored_slug.split("~d", 1)[0]
    slug_released = "~d" in stored_slug
    owner_user_id = int(space.owner_user_id or 0)
    previous_status = int(space.status if space.status is not None else SPACE_STATUS_ENABLED)
    actor_user_id = _uid(user_info)

    # 阶段一：只置停用，**保持 slug 占位不释放**（review H10）。
    # 先释放 slug 再移动目录有一个致命窗口：并发创建同名空间会把目录建在旧 slug 上，
    # 紧接着我们的 `os.rename(source, target)` 就把别人刚建好的目录搬进 `.deleted/`。
    if previous_status != SPACE_STATUS_DISABLED:
        space.status = SPACE_STATUS_DISABLED
        await db.commit()
    await invalidate_acl_snapshot([owner_user_id, actor_user_id])

    source = _space_dir(stored_slug)
    if not os.path.exists(source):
        # 目录已不在（重复删除 / 并发赢家已移走）：删除目标已达成，补齐 slug 释放即可。
        await _release_space_slug(db, space_pk, slug, already_released=slug_released)
        return StandardResponse(data=SpaceDeleteResult(id=space_pk, slug=slug, deleted=True))

    try:
        target = _unique_deleted_target(slug)
        deleted_epoch = _extract_deleted_dir_epoch(target, slug) or int(time.time())
        os.makedirs(_deleted_root(), mode=0o770, exist_ok=True)
        os.rename(source, target)
    except OSError as exc:
        if not os.path.exists(source):
            # 并发删除赢了这次竞态：删除目标已达成，保持 disabled。
            logger.info(
                "[fs_team] 空间 %s 的目录在移动前已被并发移除，按删除成功处理: %s",
                slug,
                exc,
            )
            await _release_space_slug(db, space_pk, slug, already_released=slug_released)
            return StandardResponse(data=SpaceDeleteResult(id=space_pk, slug=slug, deleted=True))
        # 目录没动过 → slug 从未被释放，**只回滚 status** 即可：既不会撞 slug 唯一键，
        # 也不会出现「启用但 slug 已被改掉、磁盘目录对不上」的错位状态。
        await db.execute(
            update(FsShareSpace).where(FsShareSpace.id == space_pk).values(status=previous_status)
        )
        await db.commit()
        await invalidate_acl_snapshot([owner_user_id, actor_user_id])
        raise HTTPException(
            status_code=500,
            detail=f"空间目录移动失败，已恢复启用状态: {exc}",
        ) from exc

    # 阶段二：目录确认已移走，此时才释放 slug（复用同时间戳消除跨秒失配）。
    await _release_space_slug(
        db,
        space_pk,
        slug,
        already_released=slug_released,
        deleted_epoch=deleted_epoch,
    )
    # 停用会影响所有成员，但成员集合没查（与授权变更同一取舍：最迟 60s 收敛）。
    await invalidate_acl_snapshot([owner_user_id, actor_user_id])
    return StandardResponse(data=SpaceDeleteResult(id=space_pk, slug=slug, deleted=True))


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
    # 用户候选**必须**带至少 2 个字符的搜索词，且只做前缀匹配（不是包含匹配）、
    # 转义 LIKE 通配符。原因：任何登录用户都能建空间、进而调这个接口；不收敛的话
    # `q=%` 或逐字母枚举就能把全公司账号名 + 真名 + 主部门拉下来，绕过管理后台的菜单权限。
    user_rows = []
    if len(keyword) >= 2:
        escaped = (
            keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"{escaped}%"
        user_rows = (
            await db.execute(
                select(User.id, User.user_name, User.real_name)
                .where(
                    User.status == USER_STATUS_ENABLED,
                    or_(
                        User.user_name.like(pattern, escape="\\"),
                        User.real_name.like(pattern, escape="\\"),
                    ),
                )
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
    # 必须为正：0/负数既不是合法主键，也被 `owner_user_id=0`（无主空间占位）占用，
    # 放进来等于允许「预埋未来自增 ID」的授权行（review P2#4）。
    target_id: int = Field(..., gt=0)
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

    `.trash` / `.versions` 一律拒绝：前者是空间回收站（判定层只给 owner/admin，
    授权上去也不会生效，只会让名单里多一条看不懂的记录），后者是覆盖写的历史副本
    （授权等于把**所有文件**的历史正文交出去，包括他读不到的文件）。
    """
    raw_text = str(raw or "")
    if raw_text and not raw_text.strip():
        raise HTTPException(
            status_code=400,
            detail="授权路径不能是空白字符串；要操作空间根请显式留空。",
        )
    try:
        normalized = normalize_rel_path(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from app.utils.fs_access import TEAM_TRASH_DIR_NAME
    from app.utils.fs_versions import TEAM_VERSIONS_DIR_NAME

    # 大小写不敏感比较：`.VERSIONS` 在大小写不敏感文件系统上是同一个目录
    first_segment = (normalized.split("/", 1)[0] if normalized else "").casefold()
    if first_segment in {TEAM_TRASH_DIR_NAME.casefold(), TEAM_VERSIONS_DIR_NAME.casefold()}:
        raise HTTPException(
            status_code=400,
            detail=(
                f"不能对 {first_segment} 这类保留目录设置授权："
                "回收站只对空间所有者与平台管理员开放，历史副本跟随文件本身的权限。"
            ),
        )
    return normalized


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


async def _assert_grant_targets_active(
    db: AsyncSession,
    grants: list["GrantItem"],
    existing: dict[tuple[str, int], tuple[str, bool]] | set[tuple[str, int]],
) -> None:
    """校验本次新增、提权或扩权的授权对象必须存在且处于启用状态。

    - 已在名单里的历史对象：仅在 `permission` 未升级（`read -> write`）且
      `include_children` 未扩大（`False -> True`）时豁免活跃校验，禁止对已停用对象提权或扩权；
    - `user`：必须存在于 `User` 表且 `status == USER_STATUS_ENABLED`；
    - `dept`：必须存在于 `Department` 表且 `status == DEPARTMENT_STATUS_ENABLED`；
    - `role`：必须存在于 `Role` 表。
    """
    pending: list[GrantItem] = []
    for g in grants:
        key = (g.target_type, int(g.target_id))
        if isinstance(existing, dict):
            prev = existing.get(key)
            if prev is None:
                pending.append(g)
                continue
            old_perm, old_ic = prev
            upgraded_perm = old_perm != "write" and g.permission == "write"
            expanded_children = (not old_ic) and bool(g.include_children)
            if upgraded_perm or expanded_children:
                pending.append(g)
        else:
            if key not in existing:
                pending.append(g)
    if not pending:
        return
    by_type: dict[str, set[int]] = {"user": set(), "dept": set(), "role": set()}
    for grant in pending:
        by_type[grant.target_type].add(int(grant.target_id))

    found_users: dict[int, int] = {}
    if by_type["user"]:
        rows = (
            await db.execute(
                select(User.id, User.status).where(User.id.in_(list(by_type["user"])))
            )
        ).all()
        found_users = {int(uid): int(status) for uid, status in rows}

    found_depts: dict[int, int] = {}
    if by_type["dept"]:
        rows = (
            await db.execute(
                select(Department.id, Department.status).where(
                    Department.id.in_(list(by_type["dept"]))
                )
            )
        ).all()
        found_depts = {int(did): int(status) for did, status in rows}

    found_roles: set[int] = set()
    if by_type["role"]:
        role_rows = (
            await db.execute(select(Role.id).where(Role.id.in_(list(by_type["role"]))))
        ).scalars().all()
        found_roles = {int(rid) for rid in role_rows}

    for grant in pending:
        tid = int(grant.target_id)
        if grant.target_type == "user":
            if tid not in found_users:
                raise HTTPException(
                    status_code=400,
                    detail=f"授权用户不存在（id={tid}）。",
                )
            if found_users[tid] != USER_STATUS_ENABLED:
                raise HTTPException(
                    status_code=400,
                    detail=f"授权用户已停用（id={tid}），请先启用后再授权。",
                )
        elif grant.target_type == "dept":
            if tid not in found_depts:
                raise HTTPException(
                    status_code=400,
                    detail=f"授权部门不存在（id={tid}）。",
                )
            if found_depts[tid] != DEPARTMENT_STATUS_ENABLED:
                raise HTTPException(
                    status_code=400,
                    detail=f"授权部门已停用（id={tid}），请先启用后再授权。",
                )
        elif grant.target_type == "role":
            if tid not in found_roles:
                raise HTTPException(
                    status_code=400,
                    detail=f"授权角色不存在（id={tid}）。",
                )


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
    space = await _load_space(db, space_id, for_update=True)
    _assert_space_admin(space, user_info)

    target = _normalize_rel(body.rel_path)
    # `include_children` 只对部门有意义：用户/角色带 True 会被误读成「含下级」，
    # 落库后与鉴权口径不一致（review P2#4）。
    grants = [
        g.model_copy(update={"include_children": False}) if g.target_type != "dept" else g
        for g in _dedupe_grants(body.grants)
    ]
    for grant in grants:
        if grant.target_type not in TARGET_TYPES:
            raise HTTPException(status_code=400, detail="不支持的授权对象类型。")
        if grant.permission not in PERMISSIONS:
            raise HTTPException(status_code=400, detail="不支持的权限级别。")
        if int(grant.target_id) <= 0:
            raise HTTPException(status_code=400, detail="授权对象 ID 不合法。")

    # 失效名单必须在 DELETE **之前**取：整体提交时「被移除的人」只存在于旧名单里，
    # 删除之后再也查不到。漏掉他们的后果是——撤销授权后其缓存快照仍有写权限，
    # 最迟 60s（快照 TTL）内仍能真实写入，用户会以为「撤权没生效」。
    previous_rows = (
        await db.execute(
            select(
                FsShareGrant.target_type,
                FsShareGrant.target_id,
                FsShareGrant.include_children,
                FsShareGrant.permission,
            ).where(
                FsShareGrant.space_id == space_id,
                FsShareGrant.rel_path == target,
            )
        )
    ).all()
    previous_user_ids = {
        int(target_id)
        for target_type, target_id, _ic, _perm in previous_rows
        if target_type == TARGET_USER
    }
    # 已经在名单里的历史对象：仅当未提权（read->write）且未扩权（include_children False->True）
    # 时豁免活跃校验，防止无关编辑被阻断的同时禁止对已停用对象提权或扩权。
    previous_targets = {
        (str(t), int(i)): (str(perm), bool(ic))
        for t, i, ic, perm in previous_rows
    }
    await _assert_grant_targets_active(db, grants, previous_targets)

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
    try:
        await db.commit()
    except IntegrityError as exc:
        # 兜底：行锁只在支持 SELECT ... FOR UPDATE 的库上生效（SQLite 会忽略）。
        # 真撞上唯一键也回 409 让前端重试，而不是一条裸 500。
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="授权正在被其他会话修改，请刷新后重试。"
        ) from exc

    # 主动失效：授权变更必须让下一次请求（尤其**新被授权的人**）看到新结果。
    #
    # 已知取舍：个人用户缓存走快路径删除；部门 / 角色成员不逐个展开，
    # 统一由 `invalidate_acl_snapshot()` 的全局版本号兜底（下一次请求即重算）。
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


@router.get("/team-spaces/{space_id}/overview", response_model=StandardResponse[SpaceOverview])
async def space_overview(
    space_id: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """空间属性详情：归属 / 时间 / 统计 / 全空间授权汇总。

    只读的一次性快照，不缓存：属性面板是低频操作，而且用户点开它往往正是为了确认
    「刚才那次授权生效了没」，给一份 60 秒前的缓存只会让人怀疑系统。

    统计用线程池跑（`os.walk` 是阻塞 IO），并带条目上限——见 `MAX_OVERVIEW_SCAN_ENTRIES`。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)

    directory = _space_dir(space.slug)
    # 与列表接口同一套：`os.walk` 是阻塞 IO，丢到线程里跑，别卡住事件循环
    usage_bytes, files, dirs, truncated = await asyncio.to_thread(
        _scan_team_space_sync, directory
    )

    rows = (
        await db.execute(
            select(FsShareGrant).where(FsShareGrant.space_id == space_id)
        )
    ).scalars().all()
    names = await _resolve_target_names(db, rows)
    grants = [
        SpaceOverviewGrant(
            target_type=row.target_type,
            target_id=int(row.target_id),
            target_name=names.get((row.target_type, int(row.target_id))),
            permission=row.permission,
            rel_path=row.rel_path,
            include_children=bool(row.include_children),
        )
        for row in rows
    ]
    # 按对象去重：同一个人被分别授权了 3 个目录，成员数算 1 而不是 3
    targets = {(row.target_type, int(row.target_id)) for row in rows}

    return StandardResponse(data=SpaceOverview(
        id=space.id,
        slug=space.slug,
        name=space.name,
        description=space.description,
        status=int(space.status if space.status is not None else SPACE_STATUS_ENABLED),
        owner_user_id=int(space.owner_user_id or 0),
        # 所有者的权限来自 `owner_user_id`、**不来自 grant 行**，所以按 grant 行解析出来的
        # `names` 里永远没有他——直接取会得到 None，前端按约定回退成「已删除账号 #id」，
        # 让正常空间看起来像负责人已离职。所有者名字必须走 `_owner_names()`（与列表同源）。
        owner_user_name=(await _owner_names(db, [space])).get(
            int(space.owner_user_id or 0)
        ),
        created_at=_iso_or_none(getattr(space, "created_at", None)),
        updated_at=_iso_or_none(getattr(space, "updated_at", None)),
        stats=SpaceOverviewStats(
            files=files,
            dirs=dirs,
            usage_bytes=usage_bytes,
            grant_targets=len(targets),
            truncated=truncated,
        ),
        grants=grants,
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
    covering = [row for row in rows if rel_path_covers_exact(row.rel_path, target)]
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
