"""工作台视图分享：快照、目标解析与接收保存。

分享只复制视图的布局与组件配置，不复制业务数据。接收人确认保存时，快照会
加入接收人自己的工作台布局，并继续遵守组件白名单、个人卡片数据隔离与视图
数量上限，因此不会绕过 :mod:`workbench_layout_service` 的既有约束。
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.department import (
    DEPARTMENT_STATUS_ENABLED,
    Department,
    UserDepartment,
)
from app.models.permission import Role, UserRoleRelation
from app.models.user import USER_STATUS_ENABLED, User
from app.models.workbench_view_share import (
    PortalWorkbenchViewShare,
    PortalWorkbenchViewShareRecipient,
)
from app.services.department_service import subtree_like_prefix
from app.services.portal_notification_service import PortalNotificationService
from app.services.workbench_layout_service import (
    MAX_VIEWS,
    WorkbenchLayoutConflictError,
    WorkbenchLayoutService,
    WorkbenchLayoutStorageUnavailableError,
    WorkbenchLayoutValidationError,
    normalize_and_validate_layout,
)

MAX_SHARE_RECIPIENTS = 200
MAX_SHARE_MESSAGE_LENGTH = 120
MAX_SHARE_TARGETS_PER_TYPE = 50
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 200
DEFAULT_TARGET_LIMIT = 30
MAX_TARGET_LIMIT = 100
SHARE_STATUS_PENDING = "PENDING"
SHARE_STATUS_ACCEPTED = "ACCEPTED"
SHARE_STATUSES = (SHARE_STATUS_PENDING, SHARE_STATUS_ACCEPTED)
TARGET_TYPE_USER = "user"
TARGET_TYPE_DEPARTMENT = "department"
TARGET_TYPE_ROLE = "role"
TARGET_TYPES = (TARGET_TYPE_USER, TARGET_TYPE_DEPARTMENT, TARGET_TYPE_ROLE)


class WorkbenchViewShareValidationError(ValueError):
    """分享参数或分享范围不合法。"""


class WorkbenchViewShareNotFoundError(LookupError):
    """分享记录或来源视图不存在。"""


class WorkbenchViewSharePermissionError(PermissionError):
    """当前用户无权处理该分享。"""


class WorkbenchViewShareConflictError(RuntimeError):
    """分享已处理、组件视图已满或布局版本冲突。"""


class WorkbenchViewShareStorageUnavailableError(RuntimeError):
    """工作台布局表尚未完成迁移或存储不可用。"""


@dataclass(frozen=True)
class ShareScope:
    """解析后的实际接收人与原始目标摘要。"""

    recipient_ids: list[int]
    targets: list[dict[str, Any]]


def normalize_target_ids(values: Iterable[Any] | None) -> list[int]:
    """去重并校验目标 ID；无效值直接拒绝，不能静默扩大或缩小分享范围。"""
    result: list[int] = []
    seen: set[int] = set()
    for raw in values or ():
        if isinstance(raw, bool) or raw is None:
            raise WorkbenchViewShareValidationError("接收对象 ID 无效")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise WorkbenchViewShareValidationError("接收对象 ID 无效") from exc
        if value <= 0:
            raise WorkbenchViewShareValidationError("接收对象 ID 无效")
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def merge_recipient_ids(
    direct_ids: Iterable[int],
    department_member_ids: Iterable[int],
    role_member_ids: Iterable[int],
    *,
    source_user_id: int,
) -> list[int]:
    """三类接收范围取并集、排除分享人，按用户 ID 排序保证落库顺序稳定。"""
    merged: set[int] = set()
    for group in (direct_ids, department_member_ids, role_member_ids):
        for raw in group or ():
            if isinstance(raw, bool):
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0 and value != int(source_user_id):
                merged.add(value)
    return sorted(merged)


def build_share_view_snapshot(view: Mapping[str, Any]) -> dict[str, Any]:
    """把已保存视图归一化成不可变分享快照。

    复用现有布局校验可保证组件白名单、配置清洗与个人卡片隔离规则完全一致；
    尤其是 notes / focus_countdown 的个人数据不能通过分享被带走。
    """
    raw_view = dict(view)
    normalized = normalize_and_validate_layout(
        views=[raw_view],
        active_view_id=str(raw_view.get("id") or ""),
        enforce_size_limit=True,
    )
    return normalized["views"][0]


def unique_shared_view_name(
    requested_name: str | None,
    existing_names: Sequence[str],
) -> str:
    """给接收视图生成同名安全的名称，后缀规则与现有工作台保持一致。"""
    raw = (requested_name or "").strip()
    base = raw[:32] if raw else "分享的视图"
    existing = {
        str(name or "").strip().lower()
        for name in existing_names
        if str(name or "").strip()
    }
    if base.lower() not in existing:
        return base
    suffix = 2
    while True:
        suffix_text = f" {suffix}"
        prefix = base[: max(1, 32 - len(suffix_text))].rstrip()
        candidate = f"{prefix}{suffix_text}"
        if candidate.lower() not in existing:
            return candidate
        suffix += 1


def build_accepted_layout(
    *,
    current_layout: Mapping[str, Any],
    snapshot_view: Mapping[str, Any],
    requested_name: str | None,
) -> dict[str, Any]:
    """把分享快照追加到接收人现有布局，返回完整 layout 与新视图标识。

    视图 ID 与组件 ID 都重新分配；组件 ID 的去重交给布局归一化器处理，避免与
    接收人已有组件（尤其是个人卡片状态）串台。
    """
    current_views = list(current_layout.get("views") or [])
    if len(current_views) >= MAX_VIEWS:
        raise WorkbenchViewShareConflictError(
            f"最多允许创建 {MAX_VIEWS} 个工作台视图，请先删除一个视图再保存"
        )
    existing_ids = {str(view.get("id") or "") for view in current_views}
    new_view_id = f"shared-{uuid.uuid4().hex[:16]}"
    while new_view_id in existing_ids:
        new_view_id = f"shared-{uuid.uuid4().hex[:16]}"

    existing_names = [str(view.get("name") or "") for view in current_views]
    requested = (requested_name or "").strip() or str(snapshot_view.get("name") or "")
    saved_name = unique_shared_view_name(requested, existing_names)
    new_widgets = copy.deepcopy(snapshot_view.get("widgets") or [])
    for widget in new_widgets:
        # 个人卡片状态在 Redis 中按 user_id + widget_id 保存，删除后的旧状态还会保留一段时间。
        # 若沿用分享人的组件 ID，接收人重新接受同一份分享时会读到自己的旧副本状态；
        # 因此每个组件都分配新的 ID，让接收副本从干净的个人卡片状态开始。
        widget["id"] = f"shared-w-{uuid.uuid4().hex[:16]}"
    new_view = {
        "id": new_view_id,
        "name": saved_name,
        "preset": str(snapshot_view.get("preset") or "custom")[:32],
        "widgets": new_widgets,
    }
    normalized = normalize_and_validate_layout(
        views=current_views + [new_view],
        active_view_id=new_view_id,
        default_view_id=current_layout.get("default_view_id"),
    )
    return {
        "active_view_id": new_view_id,
        "default_view_id": normalized["default_view_id"],
        "views": normalized["views"],
        "schema_version": normalized["schema_version"],
        "saved_view_id": new_view_id,
        "saved_view_name": saved_name,
    }


# ---------------------------------------------------------------------------
# 数据库查询辅助
# ---------------------------------------------------------------------------


def _user_id(user: Mapping[str, Any] | None) -> int:
    raw = (user or {}).get("user_id") or (user or {}).get("id")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise WorkbenchViewShareValidationError("用户身份无效") from exc


def _display_name(user: Any) -> str:
    if isinstance(user, Mapping):
        return str(
            user.get("real_name")
            or user.get("user_name")
            or user.get("user_id")
            or "同事"
        )
    return str(
        getattr(user, "real_name", None)
        or getattr(user, "user_name", None)
        or getattr(user, "id", None)
        or "同事"
    )


def _to_iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def _bounded_limit(value: Any, default: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(1, min(parsed, maximum))


def _clean_search_keyword(keyword: str | None) -> str:
    text = (keyword or "").strip()
    if len(text) > 50:
        raise WorkbenchViewShareValidationError("搜索关键词过长")
    return text


def _target_user_summary(row: Any) -> dict[str, Any]:
    user_id, user_name, real_name, department = row
    return {
        "id": int(user_id),
        "name": str(real_name or user_name or user_id),
        "user_name": str(user_name or ""),
        "department": str(department or ""),
    }


async def _department_name_by_code(session: AsyncSession) -> dict[str, str]:
    """在应用层组装部门名，避免 users.dept_code 与 departments.code 的 MySQL 排序规则冲突。"""
    rows = (await session.execute(select(Department.code, Department.name))).all()
    return {
        str(code): str(name or "")
        for code, name in rows
        if code is not None
    }


async def _enabled_department_member_sets(
    session: AsyncSession,
    *,
    department_ids: Sequence[int],
) -> tuple[list[dict[str, Any]], dict[int, set[int]]]:
    """读取所选启用部门的子树成员集合，自动剔除停用账号。"""
    if not department_ids:
        return [], {}
    rows = (
        await session.execute(
            select(
                Department.id,
                Department.name,
                Department.path,
                Department.status,
                Department.code,
            ).where(Department.id.in_(list(department_ids)))
        )
    ).all()
    found = {
        int(dept_id): {
            "id": int(dept_id),
            "name": str(name or ""),
            "path": str(path or "/"),
            "status": int(status or 0),
            "code": str(code or ""),
        }
        for dept_id, name, path, status, code in rows
    }
    invalid = [
        str(dept_id)
        for dept_id in department_ids
        if dept_id not in found or found[dept_id]["status"] != DEPARTMENT_STATUS_ENABLED
    ]
    if invalid:
        raise WorkbenchViewShareValidationError(
            "以下部门不存在或已停用：" + "、".join(invalid)
        )

    selected = [found[dept_id] for dept_id in department_ids]
    conditions = [
        Department.path.like(subtree_like_prefix(str(item["path"])))
        for item in selected
    ]
    subtree_rows = (
        await session.execute(
            select(Department.id, Department.path).where(
                or_(*conditions),
            )
        )
    ).all()
    subtree = {int(dept_id): str(path or "/") for dept_id, path in subtree_rows}
    subtree_ids = list(subtree.keys())
    members_by_dept: dict[int, set[int]] = {dept_id: set() for dept_id in subtree_ids}
    if subtree_ids:
        member_rows = (
            await session.execute(
                select(UserDepartment.dept_id, UserDepartment.user_id)
                .join(User, User.id == UserDepartment.user_id)
                .where(
                    UserDepartment.dept_id.in_(subtree_ids),
                    User.status == USER_STATUS_ENABLED,
                )
            )
        ).all()
        for dept_id, member_id in member_rows:
            members_by_dept.setdefault(int(dept_id), set()).add(int(member_id))

    result_members: dict[int, set[int]] = {}
    for item in selected:
        path = str(item["path"])
        subtree_member_ids: set[int] = set()
        for dept_id, dept_path in subtree.items():
            if dept_path.startswith(path):
                subtree_member_ids.update(members_by_dept.get(dept_id, set()))
        result_members[item["id"]] = subtree_member_ids
    return selected, result_members


async def _role_member_sets(
    session: AsyncSession,
    *,
    role_ids: Sequence[int],
) -> tuple[list[dict[str, Any]], dict[int, set[int]]]:
    if not role_ids:
        return [], {}
    rows = (
        await session.execute(
            select(Role.id, Role.name, Role.code).where(Role.id.in_(list(role_ids)))
        )
    ).all()
    found = {
        int(role_id): {
            "id": int(role_id),
            "name": str(name or ""),
            "code": str(code or ""),
        }
        for role_id, name, code in rows
    }
    invalid = [str(role_id) for role_id in role_ids if role_id not in found]
    if invalid:
        raise WorkbenchViewShareValidationError(
            "以下角色不存在：" + "、".join(invalid)
        )
    member_rows = (
        await session.execute(
            select(UserRoleRelation.role_id, UserRoleRelation.user_id)
            .join(User, User.id == UserRoleRelation.user_id)
            .where(
                UserRoleRelation.role_id.in_(list(role_ids)),
                User.status == USER_STATUS_ENABLED,
            )
        )
    ).all()
    members: dict[int, set[int]] = {int(role_id): set() for role_id in role_ids}
    for role_id, member_id in member_rows:
        members.setdefault(int(role_id), set()).add(int(member_id))
    return [found[role_id] for role_id in role_ids], members


# ---------------------------------------------------------------------------
# 对象选择、送达预览与发送
# ---------------------------------------------------------------------------


async def search_share_targets(
    session: AsyncSession,
    *,
    user_id: int,
    target_type: str,
    keyword: str = "",
    limit: int = DEFAULT_TARGET_LIMIT,
) -> dict[str, Any]:
    if target_type not in TARGET_TYPES:
        raise WorkbenchViewShareValidationError("接收对象类型无效")
    text = _clean_search_keyword(keyword)
    result_limit = _bounded_limit(limit, DEFAULT_TARGET_LIMIT, MAX_TARGET_LIMIT)
    pattern = f"%{text}%"

    if target_type == TARGET_TYPE_USER:
        stmt = (
            select(User.id, User.user_name, User.real_name, User.dept_code)
            .where(
                User.id != int(user_id),
                User.status == USER_STATUS_ENABLED,
            )
        )
        if text:
            stmt = stmt.where(
                or_(User.user_name.like(pattern), User.real_name.like(pattern))
            )
        stmt = stmt.order_by(User.user_name.asc(), User.id.asc()).limit(result_limit)
        rows = (await session.execute(stmt)).all()
        department_names = await _department_name_by_code(session)
        return {
            "target_type": target_type,
            "items": [
                _target_user_summary(
                    (
                        user_id,
                        user_name,
                        real_name,
                        department_names.get(str(dept_code or ""), ""),
                    )
                )
                for user_id, user_name, real_name, dept_code in rows
            ],
        }

    if target_type == TARGET_TYPE_DEPARTMENT:
        rows = (
            await session.execute(
                select(
                    Department.id,
                    Department.name,
                    Department.description,
                    Department.code,
                    Department.path,
                    Department.sort_order,
                    Department.status,
                )
                .order_by(
                    Department.path.asc(),
                    Department.sort_order.asc(),
                    Department.id.asc(),
                )
            )
        ).all()
        member_rows = (
            await session.execute(
                select(UserDepartment.dept_id, UserDepartment.user_id)
                .join(User, User.id == UserDepartment.user_id)
                .where(User.status == USER_STATUS_ENABLED)
            )
        ).all()
        members_by_dept: dict[int, set[int]] = {}
        for dept_id, member_id in member_rows:
            members_by_dept.setdefault(int(dept_id), set()).add(int(member_id))
        candidates = [
            {
                "id": int(dept_id),
                "name": str(name or ""),
                "description": str(description or ""),
                "code": str(code or ""),
                "path": str(path or "/"),
            }
            for dept_id, name, description, code, path, _sort_order, status in rows
            if int(status or 0) == DEPARTMENT_STATUS_ENABLED
        ]
        dept_nodes = [
            {"id": int(dept_id), "path": str(path or "/")}
            for dept_id, _name, _description, _code, path, _sort_order, _status in rows
        ]
        if text:
            folded = text.casefold()
            candidates = [
                item for item in candidates
                if folded in item["name"].casefold()
                or folded in item["description"].casefold()
                or folded in item["code"].casefold()
            ]
        output: list[dict[str, Any]] = []
        for item in candidates:
            if len(output) >= result_limit:
                break
            subtree_ids = [
                node["id"] for node in dept_nodes
                if node["path"].startswith(item["path"])
            ]
            members: set[int] = set()
            for dept_id in subtree_ids:
                members.update(members_by_dept.get(dept_id, set()))
            members.discard(int(user_id))
            output.append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "description": item["description"],
                    "code": item["code"],
                    "member_count": len(members),
                }
            )
        return {"target_type": target_type, "items": output}

    roles = (
        await session.execute(
            select(Role.id, Role.name, Role.description, Role.code).order_by(
                Role.name.asc(), Role.id.asc()
            )
        )
    ).all()
    member_rows = (
        await session.execute(
            select(UserRoleRelation.role_id, UserRoleRelation.user_id)
            .join(User, User.id == UserRoleRelation.user_id)
            .where(User.status == USER_STATUS_ENABLED)
        )
    ).all()
    role_members: dict[int, set[int]] = {}
    for role_id, member_id in member_rows:
        role_members.setdefault(int(role_id), set()).add(int(member_id))
    output = []
    folded = text.casefold()
    for role_id, name, description, code in roles:
        if len(output) >= result_limit:
            break
        if text and not any(
            folded in str(value or "").casefold()
            for value in (name, description, code)
        ):
            continue
        members = set(role_members.get(int(role_id), set()))
        members.discard(int(user_id))
        output.append(
            {
                "id": int(role_id),
                "name": str(name or ""),
                "description": str(description or ""),
                "code": str(code or ""),
                "member_count": len(members),
            }
        )
    return {"target_type": target_type, "items": output}


async def resolve_share_recipients(
    session: AsyncSession,
    *,
    source_user_id: int,
    user_ids: Sequence[int] | None = None,
    department_ids: Sequence[int] | None = None,
    role_ids: Sequence[int] | None = None,
) -> ShareScope:
    source_id = int(source_user_id)
    direct_ids = normalize_target_ids(user_ids)
    dept_ids = normalize_target_ids(department_ids)
    selected_role_ids = normalize_target_ids(role_ids)
    for values in (direct_ids, dept_ids, selected_role_ids):
        if len(values) > MAX_SHARE_TARGETS_PER_TYPE:
            raise WorkbenchViewShareValidationError(
                f"每类接收对象最多选择 {MAX_SHARE_TARGETS_PER_TYPE} 个"
            )
    if not direct_ids and not dept_ids and not selected_role_ids:
        return ShareScope(recipient_ids=[], targets=[])
    if source_id in direct_ids:
        raise WorkbenchViewShareValidationError("不能分享给自己")

    targets: list[dict[str, Any]] = []
    direct_enabled_ids: list[int] = []
    if direct_ids:
        user_rows = (
            await session.execute(
                select(User.id, User.user_name, User.real_name).where(
                    User.id.in_(direct_ids),
                    User.status == USER_STATUS_ENABLED,
                )
            )
        ).all()
        user_map = {
            int(row_id): {
                "id": int(row_id),
                "name": str(real_name or user_name or row_id),
                "user_name": str(user_name or ""),
            }
            for row_id, user_name, real_name in user_rows
        }
        missing = [str(uid) for uid in direct_ids if uid not in user_map]
        if missing:
            raise WorkbenchViewShareValidationError(
                "以下接收人不存在或已停用：" + "、".join(missing)
            )
        for uid in direct_ids:
            direct_enabled_ids.append(uid)
            targets.append(
                {
                    "type": TARGET_TYPE_USER,
                    "id": uid,
                    "name": user_map[uid]["name"],
                }
            )

    department_members: set[int] = set()
    if dept_ids:
        departments, member_sets = await _enabled_department_member_sets(
            session, department_ids=dept_ids
        )
        for department in departments:
            members = set(member_sets.get(department["id"], set()))
            members.discard(source_id)
            department_members.update(members)
            targets.append(
                {
                    "type": TARGET_TYPE_DEPARTMENT,
                    "id": department["id"],
                    "name": department["name"],
                    "member_count": len(members),
                }
            )

    role_members_all: set[int] = set()
    if selected_role_ids:
        roles, member_sets = await _role_member_sets(
            session, role_ids=selected_role_ids
        )
        for role in roles:
            members = set(member_sets.get(role["id"], set()))
            members.discard(source_id)
            role_members_all.update(members)
            targets.append(
                {
                    "type": TARGET_TYPE_ROLE,
                    "id": role["id"],
                    "name": role["name"],
                    "member_count": len(members),
                }
            )

    recipient_ids = merge_recipient_ids(
        direct_enabled_ids,
        department_members,
        role_members_all,
        source_user_id=source_id,
    )
    return ShareScope(recipient_ids=recipient_ids, targets=targets)


async def preview_share_targets(
    session: AsyncSession,
    *,
    user_id: int,
    user_ids: Sequence[int] | None = None,
    department_ids: Sequence[int] | None = None,
    role_ids: Sequence[int] | None = None,
) -> dict[str, Any]:
    scope = await resolve_share_recipients(
        session,
        source_user_id=user_id,
        user_ids=user_ids,
        department_ids=department_ids,
        role_ids=role_ids,
    )
    count = len(scope.recipient_ids)
    return {
        "recipient_count": count,
        "max_recipients": MAX_SHARE_RECIPIENTS,
        "allowed": 0 < count <= MAX_SHARE_RECIPIENTS,
    }


async def _notify_workbench_share(
    session: AsyncSession,
    *,
    user_id: int,
    title: str,
    content: str,
    category: str,
    share_id: str,
    metadata: dict[str, Any],
) -> None:
    await PortalNotificationService.create(
        session,
        user_id=int(user_id),
        title=title[:200],
        content=content,
        level="info",
        category=category,
        resource_type="workbench_view_share",
        resource_id=share_id,
        metadata=metadata,
    )


async def create_view_share(
    session: AsyncSession,
    *,
    user: Mapping[str, Any],
    view_id: str,
    user_ids: Sequence[int] | None = None,
    department_ids: Sequence[int] | None = None,
    role_ids: Sequence[int] | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    source_user_id = _user_id(user)
    source_view_id = str(view_id or "").strip()
    if not source_view_id or len(source_view_id) > 64:
        raise WorkbenchViewShareValidationError("工作台视图不存在或已被删除")
    direct_ids = normalize_target_ids(user_ids)
    dept_ids = normalize_target_ids(department_ids)
    selected_role_ids = normalize_target_ids(role_ids)
    if not direct_ids and not dept_ids and not selected_role_ids:
        raise WorkbenchViewShareValidationError("请选择接收对象")
    note = (message or "").strip() or None
    if note and len(note) > MAX_SHARE_MESSAGE_LENGTH:
        raise WorkbenchViewShareValidationError(
            f"附言不能超过 {MAX_SHARE_MESSAGE_LENGTH} 字"
        )

    scope = await resolve_share_recipients(
        session,
        source_user_id=source_user_id,
        user_ids=direct_ids,
        department_ids=dept_ids,
        role_ids=selected_role_ids,
    )
    if not scope.recipient_ids:
        raise WorkbenchViewShareValidationError("所选范围内没有可接收的同事")
    if len(scope.recipient_ids) > MAX_SHARE_RECIPIENTS:
        raise WorkbenchViewShareValidationError(
            f"单次最多分享给 {MAX_SHARE_RECIPIENTS} 人，请缩小分享范围"
        )

    try:
        layout = await WorkbenchLayoutService.get_layout(
            session, user_id=source_user_id
        )
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise WorkbenchViewShareStorageUnavailableError(str(exc)) from exc
    if not layout.get("storage_ready", True):
        raise WorkbenchViewShareStorageUnavailableError(
            "工作台布局表尚未初始化，请先执行数据库迁移脚本"
        )
    if layout.get("layout_invalid"):
        raise WorkbenchViewShareConflictError(
            "工作台布局数据异常，请先恢复默认布局后再分享"
        )
    source_view = next(
        (
            view
            for view in layout.get("views") or []
            if isinstance(view, Mapping) and str(view.get("id")) == source_view_id
        ),
        None,
    )
    if source_view is None:
        raise WorkbenchViewShareNotFoundError("工作台视图不存在或已被删除")
    try:
        snapshot_view = build_share_view_snapshot(source_view)
    except WorkbenchLayoutValidationError as exc:
        raise WorkbenchViewShareValidationError(
            "工作台视图数据异常，无法分享"
        ) from exc

    share_id = str(uuid.uuid4())
    now = datetime.now()
    batch = PortalWorkbenchViewShare(
        id=share_id,
        source_user_id=source_user_id,
        source_view_id=source_view_id,
        name=str(snapshot_view.get("name") or ""),
        snapshot_json=snapshot_view,
        message=note,
        targets_json=scope.targets,
        created_at=now,
    )
    session.add(batch)
    for target_user_id in scope.recipient_ids:
        session.add(
            PortalWorkbenchViewShareRecipient(
                id=str(uuid.uuid4()),
                share_id=share_id,
                target_user_id=int(target_user_id),
                status=SHARE_STATUS_PENDING,
                accepted_view_id=None,
                created_at=now,
                responded_at=None,
            )
        )
    await session.flush()
    sender_name = _display_name(user)
    notification_content = note or (
        f"对方分享了工作台视图「{batch.name}」，可在工作台「分享中心 → 收到的分享」中保存到自己的视图。"
    )
    for target_user_id in scope.recipient_ids:
        await _notify_workbench_share(
            session,
            user_id=int(target_user_id),
            title=f"{sender_name} 向你分享了工作台视图 {batch.name}",
            content=notification_content,
            category="workbench_view_share",
            share_id=share_id,
            metadata={
                "share_id": share_id,
                "view_id": source_view_id,
                "view_name": batch.name,
                "source_user_id": source_user_id,
                "open": "workbench_view_share",
                "target_tab": "received",
            },
        )
    return {
        "id": share_id,
        "view_id": source_view_id,
        "view_name": batch.name,
        "recipient_count": len(scope.recipient_ids),
        "targets": scope.targets,
        "created_at": _to_iso(now),
    }


# ---------------------------------------------------------------------------
# 列表、摘要与接收保存
# ---------------------------------------------------------------------------


async def list_sent_shares(
    session: AsyncSession,
    *,
    user_id: int,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = (
        select(PortalWorkbenchViewShare)
        .where(PortalWorkbenchViewShare.source_user_id == int(user_id))
        .order_by(
            desc(PortalWorkbenchViewShare.created_at),
            desc(PortalWorkbenchViewShare.id),
        )
        .offset(max(int(offset or 0), 0))
        .limit(_bounded_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT))
    )
    batches = (await session.execute(stmt)).scalars().all()
    total = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PortalWorkbenchViewShare)
                .where(PortalWorkbenchViewShare.source_user_id == int(user_id))
            )
        ).scalar()
        or 0
    )
    if not batches:
        return {"items": [], "total": total}
    share_ids = [batch.id for batch in batches]
    count_rows = (
        await session.execute(
            select(
                PortalWorkbenchViewShareRecipient.share_id,
                PortalWorkbenchViewShareRecipient.status,
                func.count(),
            )
            .where(PortalWorkbenchViewShareRecipient.share_id.in_(share_ids))
            .group_by(
                PortalWorkbenchViewShareRecipient.share_id,
                PortalWorkbenchViewShareRecipient.status,
            )
        )
    ).all()
    stats: dict[str, dict[str, int]] = {}
    for share_id, status, count in count_rows:
        entry = stats.setdefault(str(share_id), {"PENDING": 0, "ACCEPTED": 0})
        if status in entry:
            entry[str(status)] = int(count or 0)
    items = []
    for batch in batches:
        entry = stats.get(batch.id, {"PENDING": 0, "ACCEPTED": 0})
        items.append(
            {
                "id": batch.id,
                "view_id": batch.source_view_id,
                "view_name": batch.name,
                "message": batch.message,
                "targets": batch.targets_json or [],
                "recipient_count": entry["PENDING"] + entry["ACCEPTED"],
                "saved_count": entry["ACCEPTED"],
                "pending_count": entry["PENDING"],
                "created_at": _to_iso(batch.created_at),
            }
        )
    return {"items": items, "total": total}


async def list_received_shares(
    session: AsyncSession,
    *,
    user_id: int,
    status: str = "all",
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    if status and status not in ("all", *SHARE_STATUSES):
        raise WorkbenchViewShareValidationError("分享状态无效")
    stmt = (
        select(
            PortalWorkbenchViewShareRecipient,
            PortalWorkbenchViewShare,
            User,
        )
        .join(
            PortalWorkbenchViewShare,
            PortalWorkbenchViewShare.id == PortalWorkbenchViewShareRecipient.share_id,
        )
        .outerjoin(User, User.id == PortalWorkbenchViewShare.source_user_id)
        .where(PortalWorkbenchViewShareRecipient.target_user_id == int(user_id))
        .order_by(
            desc(PortalWorkbenchViewShareRecipient.created_at),
            desc(PortalWorkbenchViewShareRecipient.id),
        )
    )
    if status and status != "all":
        stmt = stmt.where(PortalWorkbenchViewShareRecipient.status == status)
    stmt = stmt.offset(max(int(offset or 0), 0)).limit(
        _bounded_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
    )
    rows = (await session.execute(stmt)).all()
    department_names = await _department_name_by_code(session)
    pending_count = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PortalWorkbenchViewShareRecipient)
                .where(
                    PortalWorkbenchViewShareRecipient.target_user_id == int(user_id),
                    PortalWorkbenchViewShareRecipient.status == SHARE_STATUS_PENDING,
                )
            )
        ).scalar()
        or 0
    )
    total_stmt = (
        select(func.count())
        .select_from(PortalWorkbenchViewShareRecipient)
        .where(PortalWorkbenchViewShareRecipient.target_user_id == int(user_id))
    )
    if status and status != "all":
        total_stmt = total_stmt.where(
            PortalWorkbenchViewShareRecipient.status == status
        )
    total = int(
        (
            await session.execute(total_stmt)
        ).scalar()
        or 0
    )
    items = []
    for recipient, batch, source_user in rows:
        source_dept_code = getattr(source_user, "dept_code", None)
        items.append(
            {
                "id": recipient.id,
                "share_id": recipient.share_id,
                "source_user_id": batch.source_user_id,
                "source_user_name": getattr(source_user, "user_name", None),
                "source_real_name": getattr(source_user, "real_name", None),
                "source_department": department_names.get(
                    str(source_dept_code or ""), ""
                ),
                "view": batch.snapshot_json,
                "message": batch.message,
                "status": recipient.status,
                "saved_view_id": recipient.accepted_view_id,
                "created_at": _to_iso(recipient.created_at),
                "responded_at": _to_iso(recipient.responded_at),
            }
        )
    return {"items": items, "pending_count": pending_count, "total": total}


async def share_summary(
    session: AsyncSession,
    *,
    user_id: int,
) -> dict[str, int]:
    received_pending = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PortalWorkbenchViewShareRecipient)
                .where(
                    PortalWorkbenchViewShareRecipient.target_user_id == int(user_id),
                    PortalWorkbenchViewShareRecipient.status == SHARE_STATUS_PENDING,
                )
            )
        ).scalar()
        or 0
    )
    sent_total = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PortalWorkbenchViewShare)
                .where(PortalWorkbenchViewShare.source_user_id == int(user_id))
            )
        ).scalar()
        or 0
    )
    return {"received_pending": received_pending, "sent_total": sent_total}


async def accept_view_share(
    session: AsyncSession,
    *,
    user: Mapping[str, Any],
    share_id: str,
    name: str | None = None,
) -> dict[str, Any]:
    receiver_id = _user_id(user)
    recipient_result = await session.execute(
        select(PortalWorkbenchViewShareRecipient)
        .where(PortalWorkbenchViewShareRecipient.id == str(share_id or ""))
        .with_for_update()
    )
    recipient = recipient_result.scalars().first()
    if recipient is None:
        raise WorkbenchViewShareNotFoundError("分享记录不存在")
    if int(recipient.target_user_id) != receiver_id:
        raise WorkbenchViewSharePermissionError("只有接收人可以保存该分享")
    if recipient.status != SHARE_STATUS_PENDING:
        raise WorkbenchViewShareConflictError("该分享已处理")

    batch_result = await session.execute(
        select(PortalWorkbenchViewShare).where(
            PortalWorkbenchViewShare.id == recipient.share_id
        )
    )
    batch = batch_result.scalars().first()
    if batch is None or not isinstance(batch.snapshot_json, Mapping):
        raise WorkbenchViewShareConflictError("分享内容已损坏，请让分享人重新分享")

    try:
        current_layout = await WorkbenchLayoutService.get_layout(
            session, user_id=receiver_id
        )
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise WorkbenchViewShareStorageUnavailableError(str(exc)) from exc
    if not current_layout.get("storage_ready", True):
        raise WorkbenchViewShareStorageUnavailableError(
            "工作台布局表尚未初始化，请先执行数据库迁移脚本"
        )
    if current_layout.get("layout_invalid"):
        raise WorkbenchViewShareConflictError(
            "工作台布局数据异常，请先恢复默认布局后再保存分享的视图"
        )

    requested_name = str(name or "").strip()[:32] or None
    try:
        accepted = build_accepted_layout(
            current_layout=current_layout,
            snapshot_view=batch.snapshot_json,
            requested_name=requested_name,
        )
    except WorkbenchViewShareConflictError:
        raise
    except WorkbenchLayoutValidationError as exc:
        raise WorkbenchViewShareConflictError(
            "分享内容已损坏，请让分享人重新分享"
        ) from exc

    try:
        saved_layout = await WorkbenchLayoutService.save_layout(
            session,
            user_id=receiver_id,
            views=accepted["views"],
            active_view_id=accepted["saved_view_id"],
            expected_revision=int(current_layout.get("revision") or 0),
        )
    except WorkbenchLayoutConflictError as exc:
        raise WorkbenchViewShareConflictError(str(exc)) from exc
    except WorkbenchLayoutValidationError as exc:
        raise WorkbenchViewShareValidationError(str(exc)) from exc
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise WorkbenchViewShareStorageUnavailableError(str(exc)) from exc

    now = datetime.now()
    recipient.status = SHARE_STATUS_ACCEPTED
    recipient.accepted_view_id = accepted["saved_view_id"]
    recipient.responded_at = now
    await session.flush()

    await _notify_workbench_share(
        session,
        user_id=int(batch.source_user_id),
        title=f"{_display_name(user)} 已保存你分享的工作台视图 {batch.name}",
        content=f"对方已保存为「{accepted['saved_view_name']}」，可继续独立编辑。",
        category="workbench_view_share_result",
        share_id=batch.id,
        metadata={
            "share_id": batch.id,
            "view_id": batch.source_view_id,
            "view_name": batch.name,
            "saved_view_id": accepted["saved_view_id"],
            "saved_view_name": accepted["saved_view_name"],
            "open": "workbench_view_share",
            "target_tab": "sent",
        },
    )
    return {
        "share_id": batch.id,
        "saved_view_id": accepted["saved_view_id"],
        "saved_view_name": accepted["saved_view_name"],
        "layout": saved_layout,
    }
