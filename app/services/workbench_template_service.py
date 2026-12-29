"""个人工作台「我的模板」服务。

模板保存的是一份视图 widgets[]，不是完整工作台布局：一个用户可保存多份模板，
新建视图时选一份套用；“使用模板”本身由前端的 createView 完成，不在后端写布局。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workbench_layout import PortalWorkbenchTemplate
from app.models.user import User
from app.services.workbench_layout_service import (
    WorkbenchLayoutConflictError,
    WorkbenchLayoutStorageUnavailableError,
    WorkbenchLayoutValidationError,
    _clean_text,
    _is_lock_conflict_error,
    normalize_and_validate_layout,
)

logger = logging.getLogger(__name__)

TEMPLATE_SCHEMA_VERSION = 1
MAX_TEMPLATE_NAME_LENGTH = 32
MAX_TEMPLATES_PER_USER = 50
_PG_UNIQUE_CODE_RE = re.compile(r"(?<!=)\(23505\)")


def _is_template_table_missing_error(exc: Exception) -> bool:
    message = str(exc).lower()
    if "unknown column" in message or "column " in message:
        return False
    return "portal_workbench_templates" in message and (
        "doesn't exist" in message or "does not exist" in message or "no such table" in message
    )


def _is_duplicate_template_name_error(exc: IntegrityError) -> bool:
    """区分唯一键冲突（重名）与其他完整性错误（如外键/非空约束）。"""
    orig = getattr(exc, "orig", None)
    errno = getattr(orig, "errno", None)
    if errno == 1062:
        return True
    orig_args = getattr(orig, "args", None)
    if isinstance(orig_args, tuple) and orig_args and orig_args[0] == 1062:
        return True
    pgcode = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if pgcode == "23505":
        return True
    orig_message = str(orig if orig is not None else exc).lower()
    if any(
        marker in orig_message
        for marker in (
            "duplicate entry",
            "duplicate key value violates unique constraint",
            "unique constraint failed",
            "(1062,",
        )
    ):
        return True
    return bool(_PG_UNIQUE_CODE_RE.search(orig_message))


def _storage_unavailable() -> WorkbenchLayoutStorageUnavailableError:
    return WorkbenchLayoutStorageUnavailableError(
        "工作台「我的模板」表尚未初始化，请先执行数据库迁移脚本（V247 / V145）"
    )


def normalize_and_validate_template_widgets(widgets: Any) -> List[Dict[str, Any]]:
    """用与工作台布局相同的白名单清洗一份模板的组件定义。"""
    if widgets is None:
        widgets = []
    if not isinstance(widgets, list):
        raise WorkbenchLayoutValidationError("模板组件列表格式无效")
    normalized = normalize_and_validate_layout(
        views=[{"id": "template-view", "name": "我的模板", "widgets": widgets}],
        active_view_id="template-view",
    )
    return normalized["views"][0]["widgets"]


def _template_widgets(row: PortalWorkbenchTemplate) -> tuple[List[Dict[str, Any]], bool]:
    """返回 (widgets, invalid)。

    模板是旧数据的兼容入口；只要有一张卡无法再通过当前白名单，就明确标记
    invalid，而不是让接口看上去只是「空模板」——后者容易被当成数据丢了。
    """
    payload = row.template_json if isinstance(row.template_json, dict) else {}
    raw_widgets = payload.get("widgets")
    if not isinstance(raw_widgets, list):
        logger.warning("portal_workbench_templates.id=%s 的模板 JSON 缺少 widgets[]", row.id)
        return [], True
    try:
        return normalize_and_validate_template_widgets(raw_widgets), False
    except WorkbenchLayoutValidationError:
        logger.warning("portal_workbench_templates.id=%s 的模板组件无法解析", row.id)
        return [], True


def serialize_template(row: PortalWorkbenchTemplate) -> Dict[str, Any]:
    widgets, invalid = _template_widgets(row)
    return {
        "id": int(row.id),
        "name": row.name,
        "widgets": widgets,
        "invalid": invalid,
        "schema_version": int(row.schema_version or TEMPLATE_SCHEMA_VERSION),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class WorkbenchTemplateService:
    @staticmethod
    async def list_templates(db: AsyncSession, *, user_id: int) -> Dict[str, Any]:
        try:
            # PG 下缺表会让整条事务 abort；用 SAVEPOINT 隔离，才能回 200 + storage_ready=false。
            async with db.begin_nested():
                result = await db.execute(
                    select(PortalWorkbenchTemplate)
                    .where(PortalWorkbenchTemplate.user_id == user_id)
                    .order_by(desc(PortalWorkbenchTemplate.updated_at), desc(PortalWorkbenchTemplate.id))
                    .limit(MAX_TEMPLATES_PER_USER)
                )
                rows = list(result.scalars().all())
                if len(rows) >= MAX_TEMPLATES_PER_USER:
                    # 并发修复前的历史数据可能已经超过上限；补查剩余行，避免超限模板
                    # 永远不出现在列表里、用户无法看到和删除（上限由创建流程保证）。
                    overflow = await db.execute(
                        select(PortalWorkbenchTemplate)
                        .where(PortalWorkbenchTemplate.user_id == user_id)
                        .order_by(
                            desc(PortalWorkbenchTemplate.updated_at),
                            desc(PortalWorkbenchTemplate.id),
                        )
                        .offset(MAX_TEMPLATES_PER_USER)
                    )
                    rows.extend(overflow.scalars().all())
        except (OperationalError, ProgrammingError) as exc:
            if _is_template_table_missing_error(exc):
                logger.warning("portal_workbench_templates 表尚未迁移: %s", exc)
                return {"items": [], "storage_ready": False}
            raise
        return {
            "items": [serialize_template(row) for row in rows],
            "storage_ready": True,
        }

    @staticmethod
    async def create_template(
        db: AsyncSession,
        *,
        user_id: int,
        name: str,
        widgets: Any,
    ) -> Dict[str, Any]:
        # 显式剥离 NUL（\x00），防止 PostgreSQL UTF-8 文本列写入报错 500
        clean_name = _clean_text(str(name or "").replace("\x00", ""), MAX_TEMPLATE_NAME_LENGTH).replace("\x00", "")
        if not clean_name:
            raise WorkbenchLayoutValidationError("模板名称不能为空")
        normalized_widgets = normalize_and_validate_template_widgets(widgets)
        now = datetime.now()
        try:
            # 模板数量上限必须与 INSERT 串行化：不同数据库对“查询后插入”的并发
            # 默认隔离级别都不能保证不穿透。锁用户主行（ai_agent_users.id）是
            # MySQL / PostgreSQL 都支持的跨库方案，且只影响该用户自己的模板创建。
            await db.execute(
                select(User.id).where(User.id == user_id).with_for_update()
            )
            count_result = await db.execute(
                select(func.count(PortalWorkbenchTemplate.id)).where(
                    PortalWorkbenchTemplate.user_id == user_id
                )
            )
            current_count = int(count_result.scalar_one() or 0)
            if current_count >= MAX_TEMPLATES_PER_USER:
                raise WorkbenchLayoutValidationError(
                    f"最多保存 {MAX_TEMPLATES_PER_USER} 个自定义模板"
                )
            row = PortalWorkbenchTemplate(
                user_id=user_id,
                name=clean_name,
                template_json={"widgets": normalized_widgets},
                schema_version=TEMPLATE_SCHEMA_VERSION,
                created_at=now,
                updated_at=now,
            )
            try:
                async with db.begin_nested():
                    db.add(row)
                    await db.flush()
            except IntegrityError as exc:
                if _is_duplicate_template_name_error(exc):
                    raise WorkbenchLayoutValidationError("已有同名模板，请换一个名称") from exc
                raise
        except (OperationalError, ProgrammingError) as exc:
            if _is_template_table_missing_error(exc):
                raise _storage_unavailable() from exc
            if isinstance(exc, OperationalError) and _is_lock_conflict_error(exc):
                raise WorkbenchLayoutConflictError(
                    "保存工作台模板遇到并发锁冲突，请稍后重试"
                ) from exc
            raise
        return serialize_template(row)

    @staticmethod
    async def delete_template(
        db: AsyncSession,
        *,
        user_id: int,
        template_id: int,
    ) -> bool:
        try:
            result = await db.execute(
                select(PortalWorkbenchTemplate).where(
                    PortalWorkbenchTemplate.id == template_id,
                    PortalWorkbenchTemplate.user_id == user_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await db.delete(row)
            await db.flush()
            return True
        except (OperationalError, ProgrammingError) as exc:
            if _is_template_table_missing_error(exc):
                raise _storage_unavailable() from exc
            if isinstance(exc, OperationalError) and _is_lock_conflict_error(exc):
                raise WorkbenchLayoutConflictError(
                    "删除工作台模板遇到并发锁冲突，请稍后重试"
                ) from exc
            raise
