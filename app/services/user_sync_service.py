import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.department import Department
from app.models.sync_log import SYNC_SOURCE_THIRD_PARTY
from app.services.sync_log_service import SyncLogService
from app.models.user import User
from app.schemas.user_sync import (
    ThirdPartyUserSyncConfig,
    ThirdPartyUserSyncDeptSync,
    ThirdPartyUserSyncExtraDataMapping,
    ThirdPartyUserSyncFieldMap,
)
from app.services.auth_service import AuthService
from app.services.config_service import ConfigService
from app.services.data_adapter.factory import get_adapter
from app.services.db_connection_service import DbConnectionService

logger = logging.getLogger(__name__)

CONFIG_KEY = "third_party_user_sync_config"
SYNC_REMARK_PREFIX = "第三方同步"


class UserSyncService:
    @staticmethod
    def _default_config() -> ThirdPartyUserSyncConfig:
        return ThirdPartyUserSyncConfig()

    @staticmethod
    def _normalize_config_data(data: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(data or {})
        field_map = dict(payload.get("field_map") or {})
        field_map.pop("id", None)
        payload["field_map"] = field_map
        extra_mappings = payload.get("extra_data_mappings")
        if extra_mappings is None:
            payload["extra_data_mappings"] = []
        return payload

    @staticmethod
    async def get_config() -> ThirdPartyUserSyncConfig:
        raw = await ConfigService.get(CONFIG_KEY)
        if not raw:
            return UserSyncService._default_config()
        try:
            data = json.loads(raw)
            return ThirdPartyUserSyncConfig(**UserSyncService._normalize_config_data(data))
        except Exception as exc:
            logger.warning("Invalid third_party_user_sync_config: %s", exc)
            return UserSyncService._default_config()

    @staticmethod
    async def save_config(
        config: ThirdPartyUserSyncConfig,
        changed_by: str = "admin",
    ) -> ThirdPartyUserSyncConfig:
        payload = config.model_dump()
        await ConfigService.set_config(
            CONFIG_KEY,
            json.dumps(payload, ensure_ascii=False),
            description="第三方用户同步配置（数据源、表、字段映射、定时周期）",
            category="other",
            is_secret=False,
            changed_by=changed_by,
            change_reason="更新第三方用户同步配置",
        )
        from app.services.ai.scheduler_service import scheduler_service

        await scheduler_service.reschedule_third_party_user_sync(config)
        return config

    @staticmethod
    def schedule_to_cron(schedule: str) -> Optional[Dict[str, Any]]:
        if schedule == "hourly":
            return {"minute": 0}
        if schedule == "daily":
            return {"hour": 2, "minute": 0}
        if schedule == "weekly":
            return {"day_of_week": "mon", "hour": 2, "minute": 0}
        return None

    @staticmethod
    def _quote_ident(name: str, db_type: str) -> str:
        safe = (name or "").strip()
        if not safe or not re.match(r"^[A-Za-z0-9_$.]+$", safe):
            raise ValueError(f"非法标识符: {name}")
        db = str(db_type or "mysql").strip().lower()
        if db in ("sqlserver", "mssql"):
            return f"[{safe.replace(']', ']]')}]"
        if db == "oracle":
            return f'"{safe.upper()}"'
        if db in ("dameng", "dm", "dm8"):
            # 达梦默认使用双引号标识符；用列表返回的真实对象名，保留引号对象的大小写。
            return f'"{safe}"'
        return f"`{safe.replace('`', '``')}`"

    @staticmethod
    def _quote_alias(alias: str, db_type: str) -> str:
        """SQL 别名也按标识符大小写规则处理。

        Oracle/DM 未加双引号的别名会把 ``user_name`` 变成 ``USER_NAME``，
        下游按小写 key 取字段时会静默丢弃整个用户；MySQL 保留原样即可。
        """
        db = str(db_type or "mysql").strip().lower()
        if db in ("oracle", "dameng", "dm", "dm8"):
            return f'"{alias}"'
        return alias

    @staticmethod
    def _extra_data_alias(json_key: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_]", "_", str(json_key or "").strip())
        return f"__extra__{safe or 'field'}"

    @staticmethod
    def _serialize_extra_value(value: Any) -> Any:
        if isinstance(value, (dict, list)):
            return value
        if hasattr(value, "isoformat"):
            try:
                return value.isoformat()
            except Exception:
                pass
        return value

    @staticmethod
    def _build_extra_data_json(
        row: Dict[str, Any],
        mappings: List[ThirdPartyUserSyncExtraDataMapping],
    ) -> Optional[str]:
        payload: Dict[str, Any] = {}
        for item in mappings:
            json_key = str(item.json_key or "").strip()
            source_column = str(item.source_column or "").strip()
            if not json_key or not source_column:
                continue
            alias = UserSyncService._extra_data_alias(json_key)
            found, raw = UserSyncService._lookup_row_value(row, alias)
            if not found:
                continue
            if raw is None:
                payload[json_key] = ""
            else:
                payload[json_key] = UserSyncService._serialize_extra_value(raw)
        if not payload:
            return None
        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def _build_select_sql(
        table_name: str,
        field_map: ThirdPartyUserSyncFieldMap,
        db_type: str,
        extra_data_mappings: Optional[List[ThirdPartyUserSyncExtraDataMapping]] = None,
        dept_sync: Optional[ThirdPartyUserSyncDeptSync] = None,
    ) -> str:
        if not table_name:
            raise ValueError("未配置目标表")
        if not field_map.user_name:
            raise ValueError("用户名字段映射为必填项")

        selects: List[str] = []
        mapping = {
            "user_name": field_map.user_name,
            "real_name": field_map.real_name,
            "remark": field_map.remark,
            "email": field_map.email,
        }
        for alias, source_col in mapping.items():
            if source_col:
                alias_sql = UserSyncService._quote_alias(alias, db_type)
                selects.append(
                    f"{UserSyncService._quote_ident(source_col, db_type)} AS {alias_sql}"
                )

        for item in extra_data_mappings or []:
            json_key = str(item.json_key or "").strip()
            source_column = str(item.source_column or "").strip()
            if not json_key or not source_column:
                continue
            alias = UserSyncService._extra_data_alias(json_key)
            alias_sql = UserSyncService._quote_alias(alias, db_type)
            selects.append(
                f"{UserSyncService._quote_ident(source_column, db_type)} AS {alias_sql}"
            )

        # 部门列只在启用部门同步时选：没启用就不该对来源表多一个列依赖
        if dept_sync and dept_sync.enabled and dept_sync.source_column:
            alias_sql = UserSyncService._quote_alias("dept_code", db_type)
            selects.append(
                f"{UserSyncService._quote_ident(dept_sync.source_column, db_type)} AS {alias_sql}"
            )

        table_sql = UserSyncService._quote_ident(table_name, db_type)
        return f"SELECT {', '.join(selects)} FROM {table_sql}"

    @staticmethod
    def _format_sync_remark(remark: Optional[str]) -> str:
        text = (remark or "").strip()
        if text and not text.startswith(SYNC_REMARK_PREFIX):
            return f"{SYNC_REMARK_PREFIX}: {text}"
        if text:
            return text
        return SYNC_REMARK_PREFIX

    @staticmethod
    async def _get_adapter_for_config(
        db: AsyncSession,
        connection_config_id: int,
    ):
        config = await DbConnectionService.get_config(db, connection_config_id)
        if not config:
            raise ValueError("数据源不存在")
        return config, await get_adapter(config.name)

    @staticmethod
    async def list_tables(db: AsyncSession, connection_config_id: int) -> List[Dict[str, str]]:
        db_config, adapter = await UserSyncService._get_adapter_for_config(
            db, connection_config_id
        )
        if not hasattr(adapter, "get_tables"):
            raise ValueError(f"数据源类型 {db_config.db_type} 暂不支持表列表查询")
        return await adapter.get_tables()

    @staticmethod
    def _format_sample_value(value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False)
        elif hasattr(value, "isoformat"):
            try:
                text = value.isoformat()
            except Exception:
                text = str(value)
        else:
            text = str(value).strip()
        if not text:
            return None
        if len(text) > 80:
            return text[:77] + "..."
        return text

    @staticmethod
    async def _fetch_table_sample_row(
        adapter: Any,
        table_name: str,
        db_type: str,
    ) -> Dict[str, Any]:
        table_sql = UserSyncService._quote_ident(table_name, db_type)
        sql = f"SELECT * FROM {table_sql}"
        try:
            result = await adapter.preview(sql, limit=1)
            rows = UserSyncService._rows_to_dicts(result)
            return rows[0] if rows else {}
        except Exception as exc:
            logger.warning("Failed to fetch sample row for table %s: %s", table_name, exc)
            return {}

    @staticmethod
    async def list_columns(
        db: AsyncSession,
        connection_config_id: int,
        table_name: str,
    ) -> List[Dict[str, str]]:
        db_config, adapter = await UserSyncService._get_adapter_for_config(db, connection_config_id)
        if not hasattr(adapter, "get_columns"):
            raise ValueError("当前数据源适配器不支持列查询")
        columns = await adapter.get_columns(table_name=table_name)
        sample_row = await UserSyncService._fetch_table_sample_row(
            adapter,
            table_name,
            db_config.db_type,
        )
        enriched: List[Dict[str, str]] = []
        for col in columns:
            item = dict(col)
            sample = UserSyncService._format_sample_value(sample_row.get(col.get("name")))
            if sample is not None:
                item["sample"] = sample
            enriched.append(item)
        return enriched

    @staticmethod
    def _rows_to_dicts(result: Dict[str, Any]) -> List[Dict[str, Any]]:
        col_names = [c.get("name") for c in result.get("columns", [])]
        items: List[Dict[str, Any]] = []
        for row in result.get("rows", []):
            if isinstance(row, dict):
                items.append(row)
            else:
                items.append(dict(zip(col_names, row)))
        return items

    @staticmethod
    def _lookup_row_value(row: Dict[str, Any], key: str) -> Tuple[bool, Any]:
        """按别名取值，兼容达梦 CASE_SENSITIVE=0 时返回大写列名的情况。"""
        if key in row:
            return True, row[key]
        folded = key.casefold()
        for actual_key, value in row.items():
            if isinstance(actual_key, str) and actual_key.casefold() == folded:
                return True, value
        return False, None

    @staticmethod
    def _normalize_external_user(
        row: Dict[str, Any],
        extra_data_mappings: Optional[List[ThirdPartyUserSyncExtraDataMapping]] = None,
    ) -> Optional[Dict[str, Any]]:
        _, user_name = UserSyncService._lookup_row_value(row, "user_name")
        if user_name is None:
            return None
        username = str(user_name).strip()
        if not username:
            return None
        _, raw_dept = UserSyncService._lookup_row_value(row, "dept_code")
        dept_code = str(raw_dept).strip() if raw_dept is not None else ""
        _, real_name = UserSyncService._lookup_row_value(row, "real_name")
        _, remark = UserSyncService._lookup_row_value(row, "remark")
        _, email = UserSyncService._lookup_row_value(row, "email")
        return {
            "user_name": username,
            "real_name": str(real_name).strip() if real_name is not None else None,
            "remark": str(remark).strip() if remark is not None else None,
            "email": str(email).strip() if email is not None else None,
            "extra_data": UserSyncService._build_extra_data_json(row, extra_data_mappings or []),
            "dept_code": dept_code or None,
        }

    @staticmethod
    async def fetch_external_users(
        db: AsyncSession,
        config: ThirdPartyUserSyncConfig,
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        if not config.connection_config_id or not config.table_name:
            raise ValueError("请先配置数据源和目标表")

        db_config, adapter = await UserSyncService._get_adapter_for_config(
            db, config.connection_config_id
        )
        sql = UserSyncService._build_select_sql(
            config.table_name,
            config.field_map,
            db_config.db_type,
            config.extra_data_mappings,
            config.dept_sync,
        )
        result = await adapter.preview(sql, limit=limit)
        users: List[Dict[str, Any]] = []
        for row in UserSyncService._rows_to_dicts(result):
            normalized = UserSyncService._normalize_external_user(
                row,
                config.extra_data_mappings,
            )
            if normalized:
                users.append(normalized)
        return users

    @staticmethod
    async def preview_users(
        db: AsyncSession,
        config: Optional[ThirdPartyUserSyncConfig] = None,
    ) -> List[Dict[str, Any]]:
        cfg = config or await UserSyncService.get_config()
        external_users = await UserSyncService.fetch_external_users(db, cfg)

        usernames = [u["user_name"] for u in external_users]
        existing_names: set[str] = set()
        if usernames:
            stmt = select(User.user_name).where(User.user_name.in_(usernames))
            existing_names = set((await db.execute(stmt)).scalars().all())

        items = []
        for user in external_users:
            exists = user["user_name"] in existing_names
            items.append(
                {
                    **user,
                    "is_existing": exists,
                    "is_synced": exists,
                }
            )
        return items

    @staticmethod
    async def _resolve_sync_email(
        ext_user: Dict[str, Any],
        existing: Optional[User],
        db: AsyncSession,
    ) -> Optional[str]:
        """归一化第三方来源的邮箱，返回可安全落库的值或 None。

        返回 None 的三种情况：第三方未提供该字段、格式非法、已被其他用户占用。
        调用方据此「不写入」，从而既不把用户手工填的邮箱抹掉，也不会因为单个
        用户的邮箱冲突而让整批同步失败。
        """
        raw = ext_user.get("email")
        if not raw:
            return None
        normalized = AuthService.normalize_email(raw)   # 小写 + 格式兜底；非法→None
        if not normalized:
            logger.warning(
                "第三方同步：用户 %s 的邮箱 %r 格式非法，跳过邮箱写入",
                ext_user.get("user_name"), raw,
            )
            return None
        taken = await AuthService.is_user_email_taken(
            normalized,
            exclude_user_id=(existing.id if existing is not None else None),
            db=db,
        )
        if taken:
            logger.warning(
                "第三方同步：用户 %s 的邮箱 %s 已被其他用户占用，跳过邮箱写入",
                ext_user.get("user_name"), normalized,
            )
            return None
        return normalized

    @staticmethod
    async def _apply_external_user_to_local(
        db: AsyncSession,
        ext_user: Dict[str, Any],
        existing: Optional[User],
        need_user_id: bool = False,
    ) -> tuple:
        """写入账号字段，返回 `(created|updated, user_id)`。

        `need_user_id` 只在要同步部门时为 True：创建分支拿不到自增 id，得多查一次；
        不需要时不查，避免给原本的账号同步路径增加无谓查询。
        """
        remark = UserSyncService._format_sync_remark(ext_user.get("remark"))
        # 邮箱：第三方未提供 / 非法 / 被占用都返回 None，此时保持用户现有邮箱不动。
        email = await UserSyncService._resolve_sync_email(ext_user, existing, db)

        if existing:
            if ext_user.get("real_name"):
                existing.real_name = ext_user["real_name"]
            if email:
                existing.email = email
            existing.remark = remark
            if ext_user.get("extra_data") is not None:
                existing.extra_data = ext_user["extra_data"]
            await db.commit()
            return "updated", int(existing.id)

        await AuthService.generate_api_key(
            user_name=ext_user["user_name"],
            real_name=ext_user.get("real_name"),
            role="user",
            remark=remark,
            extra_data=ext_user.get("extra_data"),
            email=email,
            db=db,
        )
        if not need_user_id:
            return "created", None
        # generate_api_key 只回 api_key；部门同步需要用户 id，按用户名回查一次
        created_id = (await db.execute(
            select(User.id).where(User.user_name == ext_user["user_name"])
        )).scalar()
        return "created", (int(created_id) if created_id is not None else None)

    @staticmethod
    async def _link_departments(
        db: AsyncSession,
        user_id: int,
        dept_id: int,
        mode: str,
    ) -> None:
        """把用户挂到来源部门上。

        必须经 `DepartmentService`：`is_primary` 唯一性与 `users.dept_code` / `org_path`
        主部门快照都由它维护，直接写关系表会立刻制造不一致。
        """
        from app.services.department_service import DepartmentService

        service = DepartmentService(db)
        if mode == "replace":
            await service.set_user_departments(int(user_id), [int(dept_id)])
        else:
            await service.add_members(int(dept_id), [int(user_id)])

    @staticmethod
    async def run_sync(
        db: AsyncSession,
        user_names: Optional[List[str]] = None,
        config: Optional[ThirdPartyUserSyncConfig] = None,
        *,
        trigger: str = "manual",
        operator: str = "",
    ) -> Dict[str, int]:
        cfg = config or await UserSyncService.get_config()
        if not cfg.connection_config_id or not cfg.table_name:
            raise ValueError("同步配置不完整，请先保存数据源与字段映射")
        if not cfg.field_map.user_name:
            raise ValueError("用户名字段映射为必填项")

        external_users = await UserSyncService.fetch_external_users(db, cfg)
        if user_names:
            selected = {name.strip() for name in user_names if str(name).strip()}
            external_users = [u for u in external_users if u["user_name"] in selected]

        dept_sync = cfg.dept_sync
        dept_enabled = bool(dept_sync.enabled and dept_sync.source_column)
        # 部门 code → 部门 id 一次批量解析，避免每个用户回查一次部门表
        dept_code_to_id: Dict[str, int] = {}
        if dept_enabled:
            codes = {
                str(u.get("dept_code")).strip()
                for u in external_users
                if u.get("dept_code")
            }
            if codes:
                rows = await db.execute(
                    select(Department.code, Department.id).where(
                        Department.code.in_(codes)
                    )
                )
                dept_code_to_id = {str(code): int(pk) for code, pk in rows.all()}

        created = 0
        updated = 0
        failed = 0
        dept_linked = 0
        dept_skipped = 0

        for ext_user in external_users:
            username = ext_user["user_name"]
            raw_code = (ext_user.get("dept_code") or "").strip()
            dept_id = dept_code_to_id.get(raw_code) if (dept_enabled and raw_code) else None
            try:
                existing = (
                    await db.execute(select(User).where(User.user_name == username))
                ).scalar_one_or_none()
                action, user_id = await UserSyncService._apply_external_user_to_local(
                    db,
                    ext_user,
                    existing,
                    need_user_id=dept_id is not None,
                )
                if action == "created":
                    created += 1
                else:
                    updated += 1

                if dept_id is not None and user_id is not None:
                    await UserSyncService._link_departments(
                        db, user_id, dept_id, dept_sync.mode
                    )
                    await db.commit()
                    from app.services.fs_share_access import invalidate_user_acl_snapshots

                    await invalidate_user_acl_snapshots([user_id])
                    dept_linked += 1
                elif dept_enabled and raw_code:
                    # 平台没有这个部门 code：账号照常同步，只跳过部门归属
                    dept_skipped += 1
                    logger.warning(
                        "第三方用户 %s 的部门编码 %s 在本平台不存在，已跳过部门归属",
                        username,
                        raw_code,
                    )
            except Exception as exc:
                await db.rollback()
                logger.error("Failed to sync third-party user %s: %s", username, exc)
                failed += 1

        result = {
            "created": created,
            "updated": updated,
            "failed": failed,
            "dept_linked": dept_linked,
            "dept_skipped": dept_skipped,
        }

        # 落同步日志（旁路）。与 LDAP 同步共用一张表，前端两个 drawer 用同一套 tab。
        # 这里没有「跳过」概念（全量覆盖写），dept_* 是部门挂靠统计，一并进 detail。
        await SyncLogService.record(
            source=SYNC_SOURCE_THIRD_PARTY,
            trigger=trigger,
            mode="refresh" if user_names else "both",
            created=created,
            updated=updated,
            skipped=0,
            failed=failed,
            duration_ms=0,
            operator=operator or ("system" if trigger == "schedule" else ""),
            detail={"dept_linked": dept_linked, "dept_skipped": dept_skipped}
            if (dept_linked or dept_skipped)
            else None,
            db=db,
        )
        return result
