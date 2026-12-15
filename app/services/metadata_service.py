
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, update, or_, String, func
from sqlalchemy.orm import selectinload
from typing import List, Optional, Dict, Any
from datetime import datetime
import asyncio
import logging
from app.models.metadata import MetaDataset, MetaTable, MetaColumn, MetaMetric, MetaRelationship
from app.services.ai.config import AgentConfigProvider
from app.services.changelog_service import ChangelogService


logger = logging.getLogger(__name__)


def build_relationship_count_stmt():
    """按数据集统计关系数（一次 GROUP BY，替代逐数据集 count 的 N+1）。

    一条关系只要源表或目标表属于某数据集就计入该数据集；跨库关系会同时计入
    两侧数据集，与详情页 get_dataset_by_id 的口径一致。COUNT(DISTINCT id) 用于
    防止同一条关系在 JOIN 中被重复计数。
    """
    return (
        select(
            MetaTable.dataset_id,
            func.count(func.distinct(MetaRelationship.id)),
        )
        .select_from(MetaRelationship)
        .join(
            MetaTable,
            or_(
                MetaTable.id == MetaRelationship.source_table_id,
                MetaTable.id == MetaRelationship.target_table_id,
            ),
        )
        .group_by(MetaTable.dataset_id)
    )


class MetadataService:
    
    # --- Dataset CRUD ---
    
    @staticmethod
    async def get_datasets(db: AsyncSession) -> List[MetaDataset]:
        # Optimized query to fetch counts
        stmt = select(MetaDataset).options(
            selectinload(MetaDataset.tables),
            selectinload(MetaDataset.metrics)
        )
        result = await db.execute(stmt)
        datasets = result.scalars().all()

        # 关系数批量统计：一条关系只要源表或目标表属于某数据集就计入该数据集
        # （跨库关系会同时计入两侧数据集，与详情页 get_dataset_by_id 同口径）。
        # 旧实现对每个数据集循环 count 一次（N+1），数据集多时会明显拖慢列表加载。
        rel_count_rows = await db.execute(build_relationship_count_stmt())
        relationship_counts: Dict[int, int] = {
            dataset_id: int(count or 0)
            for dataset_id, count in rel_count_rows.all()
        }

        for ds in datasets:
            ds.table_count = len(ds.tables)
            ds.metric_count = len(ds.metrics)
            ds.relationship_count = relationship_counts.get(ds.id, 0)

        return datasets

    @staticmethod
    async def accessible_dataset_ids(
        db: AsyncSession,
        *,
        user_id: Optional[int],
        is_admin: bool = False,
    ) -> Optional[set[int]]:
        """非管理员可访问的数据集 id 集合（``None`` = 不限制）。

        统一走 :mod:`app.services.dataset_scope_service` 解析，而不是各处手写
        `ResourcePermission` 子查询——否则「全员基线」「授权过期」「表级收窄」
        这三件事会在不同入口出现不同的口径（有的认全员、有的不认）。
        """
        if is_admin:
            return None
        if user_id is None:
            return set()
        try:
            parsed_user_id = int(user_id)
        except (TypeError, ValueError):
            return set()

        from app.services.dataset_scope_service import resolve_user_dataset_scopes

        scopes = await resolve_user_dataset_scopes(db, parsed_user_id)
        return set(scopes)

    @staticmethod
    async def list_accessible_dataset_options(
        db: AsyncSession,
        *,
        user_id: Optional[int] = None,
        is_admin: bool = False,
        status: int = 1,
    ) -> List[MetaDataset]:
        """轻量可访问数据集列表：仅主表字段，按用户 metadata 权限过滤，不做表/指标/关系统计。"""
        stmt = select(MetaDataset).where(MetaDataset.status == status)

        if not is_admin:
            allowed_ids = await MetadataService.accessible_dataset_ids(
                db, user_id=user_id, is_admin=is_admin
            )
            if not allowed_ids:
                return []
            stmt = stmt.where(MetaDataset.id.in_(sorted(allowed_ids)))

        stmt = stmt.order_by(MetaDataset.id.asc())
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def list_accessible_dataset_entries(
        db: AsyncSession,
        *,
        user_id: Optional[int] = None,
        is_admin: bool = False,
        status: int = 1,
    ) -> List[dict]:
        """可访问数据集目录 + **权限摘要**（表/字段/行级收窄与到期时间）。

        与 :meth:`list_accessible_dataset_options` 的区别：那个只回答"能不能看见这个
        数据集"，这个还回答"在里面能看见什么、什么时候失效"。摘要只在存在收窄或风险
        时才出现（``permission`` 为 ``None`` = 全部表、全部字段、无行级限制），
        避免把完整 Schema 或授权规则原文塞进模型上下文。
        """
        if is_admin:
            rows = await MetadataService.list_accessible_dataset_options(
                db, user_id=user_id, is_admin=True, status=status
            )
            return [
                {
                    "id": int(row.id),
                    "name": row.name or "",
                    "display_name": row.display_name or "",
                    "description": row.description or "",
                    "status": row.status,
                    "permission": None,
                }
                for row in rows
            ]

        try:
            uid = int(user_id) if user_id is not None else None
        except (TypeError, ValueError):
            uid = None
        if uid is None:
            return []

        from app.services.dataset_scope_service import (
            resolve_user_dataset_scopes,
            summarize_dataset_scopes,
        )

        scopes = await resolve_user_dataset_scopes(db, uid)
        if not scopes:
            return []

        stmt = (
            select(MetaDataset)
            .where(MetaDataset.status == status, MetaDataset.id.in_(sorted(scopes)))
            .order_by(MetaDataset.id.asc())
        )
        rows = list((await db.execute(stmt)).scalars().all())

        roles: List[str] = []
        try:
            from app.services.permission_service import PermissionService

            perm = await PermissionService(db).get_user_permissions(uid)
            roles = [str(item) for item in (getattr(perm, "roles", None) or [])]
        except Exception as exc:  # noqa: BLE001 - 角色取不到只影响行级档位，不影响目录
            logger.warning("[Metadata] 读取用户角色失败，行级档位可能不准: %s", exc)

        summaries = await summarize_dataset_scopes(
            db,
            scopes,
            dataset_rows=rows,
            user_roles=roles,
            user_id=uid,
        )

        return [
            {
                "id": int(row.id),
                "name": row.name or "",
                "display_name": row.display_name or "",
                "description": row.description or "",
                "status": row.status,
                "permission": summaries.get(int(row.id)),
            }
            for row in rows
        ]

    @staticmethod
    async def get_dataset_by_id(
        db: AsyncSession, 
        dataset_id: int,
        user_id: Optional[int] = None,
        is_admin: bool = False
    ) -> Optional[MetaDataset]:
        stmt = select(MetaDataset).where(MetaDataset.id == dataset_id)

        # 1. Permission Filtering (if not admin)
        if not is_admin and user_id is not None:
            allowed_ids = await MetadataService.accessible_dataset_ids(
                db, user_id=user_id, is_admin=is_admin
            )
            if not allowed_ids or int(dataset_id) not in allowed_ids:
                return None

        result = await db.execute(
            stmt.options(
                selectinload(MetaDataset.tables).selectinload(MetaTable.columns),
                selectinload(MetaDataset.metrics)
            )
        )
        ds = result.scalar_one_or_none()
        if ds:
            # Manually populate relationships
            ds.relationships = await MetadataService.get_relationships_by_dataset(db, dataset_id)
            
            # Populate counts
            ds.table_count = len(ds.tables)
            ds.metric_count = len(ds.metrics)
            ds.relationship_count = len(ds.relationships)
            
        return ds
        
    @staticmethod
    async def search_datasets(
        db: AsyncSession, 
        keyword: Optional[str] = None,
        query: Optional[str] = None,
        status: int = 1,
        user_id: Optional[int] = None,
        is_admin: bool = False
    ) -> List[MetaDataset]:
        """
        Search for datasets based on name/display_name and permissions.
        """
        stmt = select(MetaDataset).where(MetaDataset.status == status)
        
        # 1. Permission Filtering (if not admin)
        if not is_admin and user_id is not None:
            allowed_ids = await MetadataService.accessible_dataset_ids(
                db, user_id=user_id, is_admin=is_admin
            )
            if not allowed_ids:
                return []
            stmt = stmt.where(MetaDataset.id.in_(sorted(allowed_ids)))
            
        # 2. Search Query Filtering
        if query:
            stmt = stmt.where(or_(
                MetaDataset.name.ilike(f"%{query}%"),
                MetaDataset.display_name.ilike(f"%{query}%")
            ))
            
        # Pre-load tables/metrics to avoid DetachedInstanceError in external loops
        stmt = stmt.options(
            selectinload(MetaDataset.tables),
            selectinload(MetaDataset.metrics),
        )
            
        result = await db.execute(stmt)
        return result.scalars().all()

    @staticmethod
    async def get_dataset_by_name(db: AsyncSession, name: str) -> Optional[MetaDataset]:
        """按名称查找数据集，先精确匹配，再大小写不敏感兜底。

        大模型生成的 dataset_name 可能与元数据中的大小写不一致（如 HR_DS vs HR_ds），
        此处通过两阶段查询防止因大小写不匹配导致 dataset is None 报错。
        """
        # 阶段 1：精确匹配（最常见路径，性能优先）
        result = await db.execute(
            select(MetaDataset).where(MetaDataset.name == name)
        )
        ds = result.scalar_one_or_none()
        if ds is not None:
            return ds
        # 阶段 2：大小写不敏感兜底（处理 LLM 生成大小写与元数据不一致的情况）
        result_ci = await db.execute(
            select(MetaDataset).where(MetaDataset.name.ilike(name))
        )
        return result_ci.scalar_one_or_none()

    @staticmethod
    async def _mark_dataset_as_modified(db: AsyncSession, dataset_id: int):
        """
        标记数据集为“待同步”状态 (3)。
        仅当当前状态不是“同步中” (1) 时才更新。
        local 模式下由 Redis 向量自动同步，不标记 RAGFlow 待同步。
        """
        from app.services.config_service import ConfigService

        provider = await ConfigService.get("metadata_provider", default="local")
        if provider == "local":
            return

        # 查找当前状态
        stmt = select(MetaDataset.rag_sync_status).where(MetaDataset.id == dataset_id)
        current_status = await db.scalar(stmt)
        
        if current_status != 1:
            query = update(MetaDataset).where(MetaDataset.id == dataset_id).values(rag_sync_status=3)
            await db.execute(query)
            # 注意：调用者负责最后的 commit

    @staticmethod
    async def repair_stale_local_sync_flags(datasets: List[MetaDataset]) -> None:
        """local 模式下清理历史遗留的 RAGFlow 待同步标记，并触发 Redis 向量重建。"""
        from app.services.config_service import ConfigService

        provider = await ConfigService.get("metadata_provider", default="local")
        if provider != "local":
            return

        from app.services.ai.metadata_index_service import MetadataIndexService

        for ds in datasets:
            if getattr(ds, "rag_sync_status", 0) == 3:
                await MetadataIndexService.sync_local_redis_vector(ds.id)

    @staticmethod
    async def create_dataset(db: AsyncSession, data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> MetaDataset:
        dataset = MetaDataset(**data)
        db.add(dataset)
        await db.flush()  # 获取ID但不提交
        
        # 记录变更日志
        new_data = {
            "id": dataset.id,
            "name": dataset.name,
            "display_name": dataset.display_name,
            "description": dataset.description,
            "tags": dataset.tags,
            "group_name": dataset.group_name,
            "data_source": dataset.data_source,
            "status": dataset.status
        }
        await ChangelogService.log_change(
            db=db,
            resource_type="dataset",
            resource_id=str(dataset.id),
            operation="create",
            user_id=user_id,
            user_name=user_name,
            new_data=new_data,
            reason=reason
        )
        
        await db.commit()
        await db.refresh(dataset)
        await AgentConfigProvider.refresh_dataset_menu()

        # 同步本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset.id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in create_dataset: %s", ex)

        return dataset
        
    @staticmethod
    async def update_dataset(db: AsyncSession, dataset_id: int, data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> Optional[MetaDataset]:
        # 获取更新前的数据
        old_dataset = await MetadataService.get_dataset_by_id(db, dataset_id, is_admin=True)
        old_data = None
        if old_dataset:
            old_data = {
                "id": old_dataset.id,
                "name": old_dataset.name,
                "display_name": old_dataset.display_name,
                "description": old_dataset.description,
                "tags": old_dataset.tags,
                "group_name": old_dataset.group_name,
                "data_source": old_dataset.data_source,
                "status": old_dataset.status
            }
        
        query = update(MetaDataset).where(MetaDataset.id == dataset_id).values(**data)
        await db.execute(query)
        await MetadataService._mark_dataset_as_modified(db, dataset_id)
        
        # 记录变更日志
        new_dataset = await MetadataService.get_dataset_by_id(db, dataset_id, is_admin=True)
        if new_dataset and old_data:
            new_data = {
                "id": new_dataset.id,
                "name": new_dataset.name,
                "display_name": new_dataset.display_name,
                "description": new_dataset.description,
                "tags": new_dataset.tags,
                "group_name": new_dataset.group_name,
                "data_source": new_dataset.data_source,
                "status": new_dataset.status
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="dataset",
                resource_id=str(dataset_id),
                operation="update",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                new_data=new_data,
                reason=reason
            )
        
        await db.commit()

        # 同步本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset_id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in update_dataset: %s", ex)

        return await MetadataService.get_dataset_by_id(db, dataset_id, is_admin=True)

    @staticmethod
    async def delete_dataset(db: AsyncSession, dataset_id: int, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None):
        # 1. Get old data before delete
        old_dataset = await MetadataService.get_dataset_by_id(db, dataset_id, is_admin=True)
        old_data = None
        if old_dataset:
            old_data = {
                "id": old_dataset.id,
                "name": old_dataset.name,
                "display_name": old_dataset.display_name,
                "description": old_dataset.description,
                "tags": old_dataset.tags,
                "group_name": old_dataset.group_name,
                "data_source": old_dataset.data_source,
                "status": old_dataset.status
            }
        
        # 2. Get RAG ID before delete
        result = await db.execute(select(MetaDataset.rag_dataset_id).where(MetaDataset.id == dataset_id))
        rag_kb_id = result.scalar_one_or_none()

        # 3. 清理该数据集的多态权限行：ai_agent_resource_permissions 与 MetaDataset
        # 之间没有外键级联，不删除就会留下孤儿授权（权限总览按数据集列表渲染，看不见；
        # 一旦出现 ID 复用还会变成「幽灵授权」）。同一事务内完成，避免半删状态。
        from app.models.permission import ResourcePermission

        await db.execute(
            delete(ResourcePermission).where(
                ResourcePermission.resource_type == "metadata",
                ResourcePermission.resource_id == str(dataset_id),
            )
        )

        # 4. Delete Local
        query = delete(MetaDataset).where(MetaDataset.id == dataset_id)
        await db.execute(query)
        
        # 5. Record changelog before commit
        if old_data:
            await ChangelogService.log_change(
                db=db,
                resource_type="dataset",
                resource_id=str(dataset_id),
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason
            )
        
        await db.commit()
        await AgentConfigProvider.refresh_dataset_menu()

        # 级联删除本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            import asyncio
            asyncio.create_task(MetadataIndexService.delete_dataset_vectors(dataset_id))
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to delete dataset vectors: %s", ex)

        # 6. Cascade Delete RAGFlow KB (Background or Fire-and-forget)
        if rag_kb_id:
            from app.services.metadata_rag_service import MetadataRagService
            # We don't await this to keep the API responsive, or handle it in BackgroundTasks.
            # For simplicity, we just trigger it.
            asyncio.create_task(MetadataRagService.delete_rag_dataset(rag_kb_id))

    # --- Table/Column CRUD (Simplified for now) ---
    
    @staticmethod
    def _normalize_physical_name(raw: Any) -> str:
        """Strip physical names; empty after strip is invalid for upsert keys."""
        return str(raw or "").strip()

    @staticmethod
    def _pick_case_insensitive_match(rows: List[Any], physical_name: str) -> Optional[Any]:
        """Prefer exact physical_name, else first row among case-insensitive matches."""
        if not rows:
            return None
        exact = [row for row in rows if getattr(row, "physical_name", None) == physical_name]
        if exact:
            return exact[0]
        return rows[0]

    @staticmethod
    async def save_table_metadata(db: AsyncSession, dataset_id: int, table_data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> MetaTable:
        """
        Save or Update a table and its columns (upsert by physical_name within dataset).

        Matching is case-insensitive so PostgreSQL (case-sensitive UNIQUE) does not
        accumulate Orders / orders duplicates on YAML / AI re-import. Columns upsert
        the same way; non-empty incoming column lists replace stale columns.

        table_data expects: 
        {
          "physical_name": "res_room",
          "term": "机房表",
          "columns": [...]
        }
        """
        physical_name = MetadataService._normalize_physical_name(
            table_data.get("physical_name")
        )
        if not physical_name:
            raise ValueError("physical_name is required")
        table_data = {**table_data, "physical_name": physical_name}

        # 1. Find existing table (case-insensitive within dataset)
        result = await db.execute(
            select(MetaTable)
            .where(
                MetaTable.dataset_id == dataset_id,
                func.lower(MetaTable.physical_name) == physical_name.lower(),
            )
            .order_by(MetaTable.id.asc())
        )
        matches = list(result.scalars().all())
        if len(matches) > 1:
            logger.warning(
                "save_table_metadata 发现同数据集大小写重复物理表名，将更新最早一条: "
                "dataset_id=%s physical_name=%s ids=%s",
                dataset_id,
                physical_name,
                [t.id for t in matches],
            )
        existing_table = MetadataService._pick_case_insensitive_match(
            matches, physical_name
        )
        
        # 2. Get old data for changelog
        old_data = None
        operation = "create"
        if existing_table:
            operation = "update"
            # Load existing table with columns for old data
            old_table_result = await db.execute(
                select(MetaTable)
                .options(selectinload(MetaTable.columns))
                .where(MetaTable.id == existing_table.id)
            )
            old_table_with_cols = old_table_result.scalar_one()
            
            old_data = {
                "physical_name": old_table_with_cols.physical_name,
                "term": old_table_with_cols.term,
                "description": old_table_with_cols.description,
                "synonyms": old_table_with_cols.synonyms,
                "partition_fields": old_table_with_cols.partition_fields or [],
                "index_fields": old_table_with_cols.index_fields or [],
                "columns": [
                    {
                        "physical_name": col.physical_name,
                        "term": col.term,
                        "type": col.type,
                        "description": col.description,
                        "enums": col.enums,
                        "synonyms": col.synonyms,
                        "dimension_role": col.dimension_role,
                        "hierarchy_group": col.hierarchy_group,
                        "hierarchy_order": col.hierarchy_order
                    }
                    for col in old_table_with_cols.columns
                ]
            }
        
        if existing_table:
            # Update Table. Only rewrite physical_name when no sibling case-variant
            # would collide with the UNIQUE (dataset_id, physical_name) index.
            sibling_collision = any(
                t.id != existing_table.id
                and (t.physical_name or "").lower() == physical_name.lower()
                for t in matches
            )
            if not sibling_collision and existing_table.physical_name != physical_name:
                existing_table.physical_name = physical_name
            existing_table.term = table_data.get('term', existing_table.term)
            existing_table.description = table_data.get('description', existing_table.description)
            existing_table.synonyms = table_data.get('synonyms', existing_table.synonyms)
            existing_table.partition_fields = table_data.get('partition_fields', existing_table.partition_fields or [])
            existing_table.index_fields = table_data.get('index_fields', existing_table.index_fields or [])
        else:
            # Create Table
            existing_table = MetaTable(
                dataset_id=dataset_id,
                physical_name=physical_name,
                term=table_data.get('term', physical_name),
                description=table_data.get('description', ''),
                synonyms=table_data.get('synonyms', []),
                partition_fields=table_data.get('partition_fields', []),
                index_fields=table_data.get('index_fields', []),
            )
            db.add(existing_table)
            await db.flush() # flush to get ID
            
        # 2. Handle Columns (Upsert + Delete stale)
        normalized_columns: List[dict] = []
        for col in table_data.get("columns", []) or []:
            if not isinstance(col, dict):
                continue
            col_name = MetadataService._normalize_physical_name(col.get("physical_name"))
            if not col_name:
                continue
            normalized_columns.append({**col, "physical_name": col_name})
        # Dedupe incoming columns by case-insensitive physical_name (last wins)
        col_by_key: Dict[str, dict] = {}
        for col in normalized_columns:
            col_by_key[col["physical_name"].lower()] = col
        current_cols = list(col_by_key.values())
        incoming_col_names = [col["physical_name"] for col in current_cols]
        incoming_col_keys = {name.lower() for name in incoming_col_names}
        
        # Delete columns that are NOT in the incoming list
        # 注意：SQLAlchemy 会把 not_in([]) 渲染成 `physical_name NOT IN (NULL) OR (1 = 1)`，
        # 该条件恒真，会让"空字段列表"变成"删光这张表的所有字段"。因此只有入参确实
        # 提供了非空字段清单时才做清理；空列表一律跳过删除以保护既有字段。
        # 大小写不敏感：PG 上 uk_table_col 区分大小写，不能只按字面 not_in。
        if incoming_col_keys:
            existing_cols_result = await db.execute(
                select(MetaColumn).where(MetaColumn.table_id == existing_table.id)
            )
            for stale in existing_cols_result.scalars().all():
                if (stale.physical_name or "").lower() not in incoming_col_keys:
                    await db.delete(stale)
        else:
            logger.warning(
                "save_table_metadata 收到空字段列表，已跳过清理以保护既有字段: dataset_id=%s, table=%s",
                dataset_id,
                physical_name,
            )

        for col_data in current_cols:
             result_col = await db.execute(
                 select(MetaColumn)
                 .where(
                     MetaColumn.table_id == existing_table.id,
                     func.lower(MetaColumn.physical_name) == col_data["physical_name"].lower(),
                 )
                 .order_by(MetaColumn.id.asc())
             )
             col_matches = list(result_col.scalars().all())
             existing_col = MetadataService._pick_case_insensitive_match(
                 col_matches, col_data["physical_name"]
             )
             
             if existing_col:
                 # Update
                 col_collision = any(
                     c.id != existing_col.id
                     and (c.physical_name or "").lower() == col_data["physical_name"].lower()
                     for c in col_matches
                 )
                 if (
                     not col_collision
                     and existing_col.physical_name != col_data["physical_name"]
                 ):
                     existing_col.physical_name = col_data["physical_name"]
                 existing_col.term = col_data.get('term', existing_col.term)
                 # type 必须一并更新：元数据编辑表单里字段类型是可改的下拉，
                 # 此前漏写导致改类型保存后不生效（静默回退）。
                 existing_col.type = col_data.get('type', existing_col.type)
                 existing_col.description = col_data.get('description', existing_col.description)
                 existing_col.enums = col_data.get('enums', existing_col.enums)
                 existing_col.synonyms = col_data.get('synonyms', existing_col.synonyms)
                 existing_col.dimension_role = col_data.get('dimension_role', existing_col.dimension_role or 'none')
                 existing_col.hierarchy_group = col_data.get('hierarchy_group', existing_col.hierarchy_group)
                 existing_col.hierarchy_order = col_data.get('hierarchy_order', existing_col.hierarchy_order)
             else:
                 # Create
                 new_col = MetaColumn(
                     table_id=existing_table.id,
                     physical_name=col_data['physical_name'],
                     term=col_data.get('term', col_data['physical_name']),
                     type=col_data.get('type', 'String'),
                     description=col_data.get('description', ''),
                     enums=col_data.get('enums', []),
                     synonyms=col_data.get('synonyms', []),
                     dimension_role=col_data.get('dimension_role', 'none'),
                     hierarchy_group=col_data.get('hierarchy_group'),
                     hierarchy_order=col_data.get('hierarchy_order'),
                 )
                 db.add(new_col)
        
        await MetadataService._mark_dataset_as_modified(db, dataset_id)
        
        # 3. Record changelog for table operation
        new_data = {
            "physical_name": existing_table.physical_name,
            "term": existing_table.term,
            "description": existing_table.description,
            "synonyms": existing_table.synonyms,
            "partition_fields": existing_table.partition_fields or [],
            "index_fields": existing_table.index_fields or [],
            "columns": current_cols,
        }
        
        await ChangelogService.log_change(
            db=db,
            resource_type="table",
            resource_id=f"{dataset_id}:{existing_table.physical_name}",
            operation=operation,
            user_id=user_id,
            user_name=user_name,
            old_data=old_data,
            new_data=new_data,
            reason=reason or f"{operation}表 {existing_table.physical_name}"
        )
        
        await db.commit()

        # 同步本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset_id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in save_table_metadata: %s", ex)

        # Reload with columns
        result = await db.execute(
            select(MetaTable)
            .options(selectinload(MetaTable.columns))
            .where(MetaTable.id == existing_table.id)
        )
        await AgentConfigProvider.refresh_dataset_menu()
        return result.scalar_one()

    @staticmethod
    async def delete_table_metadata(db: AsyncSession, dataset_id: int, table_name: str, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None):
        """
        Delete a table by its physical name within a dataset.
        """
        # 1. Get old data BEFORE delete
        old_table_result = await db.execute(
            select(MetaTable)
            .options(selectinload(MetaTable.columns))
            .where(MetaTable.dataset_id == dataset_id, MetaTable.physical_name == table_name)
        )
        old_table = old_table_result.scalar_one_or_none()
        old_data = None
        table_id_str = table_name
        if old_table:
            table_id_str = f"{dataset_id}:{old_table.physical_name}"
            old_data = {
                "physical_name": old_table.physical_name,
                "term": old_table.term,
                "description": old_table.description,
                "synonyms": old_table.synonyms,
                "columns": [
                    {"physical_name": col.physical_name, "term": col.term, "type": col.type}
                    for col in old_table.columns
                ]
            }

        # 2. Delete
        query = delete(MetaTable).where(
            MetaTable.dataset_id == dataset_id,
            MetaTable.physical_name == table_name
        )
        await db.execute(query)
        await MetadataService._mark_dataset_as_modified(db, dataset_id)

        # 3. Record changelog
        if old_data:
            await ChangelogService.log_change(
                db=db,
                resource_type="table",
                resource_id=table_id_str,
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason or f"删除表 {table_name}"
            )

        await db.commit()

        # 同步本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset_id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in delete_table_metadata: %s", ex)

        await AgentConfigProvider.refresh_dataset_menu()

    @staticmethod
    async def batch_delete_table_metadata(db: AsyncSession, dataset_id: int, table_names: List[str], user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> int:
        """
        批量删除指定数据集下的多个表结构。
        """
        if not table_names:
            return 0

        # 1. 批量查询待删除数据记录用于记录审计日志
        old_tables_result = await db.execute(
            select(MetaTable)
            .options(selectinload(MetaTable.columns))
            .where(MetaTable.dataset_id == dataset_id, MetaTable.physical_name.in_(table_names))
        )
        old_tables = old_tables_result.scalars().all()

        for old_table in old_tables:
            table_id_str = f"{dataset_id}:{old_table.physical_name}"
            old_data = {
                "physical_name": old_table.physical_name,
                "term": old_table.term,
                "description": old_table.description,
                "synonyms": old_table.synonyms,
                "columns": [
                    {"physical_name": col.physical_name, "term": col.term, "type": col.type}
                    for col in old_table.columns
                ]
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="table",
                resource_id=table_id_str,
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason or f"批量删除表 {old_table.physical_name}"
            )

        # 2. 执行批量删除
        query = delete(MetaTable).where(
            MetaTable.dataset_id == dataset_id,
            MetaTable.physical_name.in_(table_names)
        )
        await db.execute(query)
        await MetadataService._mark_dataset_as_modified(db, dataset_id)
        await db.commit()

        # 3. 同步本地 Redis 向量与刷新缓存
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset_id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in batch_delete_table_metadata: %s", ex)

        await AgentConfigProvider.refresh_dataset_menu()
        return len(old_tables)


    # --- Metrics CRUD ---

    @staticmethod
    async def create_metric(db: AsyncSession, dataset_id: int, data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> MetaMetric:
        # Check uniqueness and handle Upsert (case-insensitive name within dataset)
        metric_name = str(data.get("name") or "").strip()
        if not metric_name:
            raise ValueError("metric name is required")
        data = {**data, "name": metric_name}
        result = await db.execute(
            select(MetaMetric)
            .where(
                MetaMetric.dataset_id == dataset_id,
                func.lower(MetaMetric.name) == metric_name.lower(),
            )
            .order_by(MetaMetric.id.asc())
        )
        metric_matches = list(result.scalars().all())
        existing_metric = None
        if metric_matches:
            exact = [m for m in metric_matches if m.name == metric_name]
            existing_metric = exact[0] if exact else metric_matches[0]
        
        if existing_metric:
            # Update Existing
            logger.info(f"Metric '{metric_name}' already exists in dataset {dataset_id}. Updating fields.")
            if (
                len(metric_matches) == 1
                and existing_metric.name != metric_name
            ):
                existing_metric.name = metric_name
            existing_metric.display_name = data.get('display_name', existing_metric.display_name)
            existing_metric.description = data.get('description', existing_metric.description)
            existing_metric.calculation_logic = data.get('calculation_logic', existing_metric.calculation_logic)
            existing_metric.unit = data.get('unit', existing_metric.unit)
            existing_metric.tags = data.get('tags', existing_metric.tags)
            existing_metric.updated_at = datetime.now()
            await MetadataService._mark_dataset_as_modified(db, dataset_id)
            await db.commit()
            await db.refresh(existing_metric)

            # 指标名称/描述会进 dataset_menu 的 Metrics 行，必须失效目录与门户导航缓存；
            # 指标接口会被推荐/导入逐条循环调用，跳过门户预热避免重复触发全量 LLM 预热
            await AgentConfigProvider.refresh_dataset_menu(warm_up=False)

            # 同步本地 Redis 向量
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(dataset_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in create_metric (existing): %s", ex)

            return existing_metric

        # Create New
        metric = MetaMetric(dataset_id=dataset_id, **data)
        if metric.tags is None:
            metric.tags = []
        db.add(metric)
        await MetadataService._mark_dataset_as_modified(db, dataset_id)
        
        # Record changelog for metric creation
        new_data = {
            "name": metric.name,
            "display_name": metric.display_name,
            "description": metric.description,
            "calculation_logic": metric.calculation_logic,
            "unit": metric.unit,
            "tags": metric.tags or []
        }
        
        await ChangelogService.log_change(
            db=db,
            resource_type="metric",
            resource_id=str(metric.name),
            operation="create",
            user_id=user_id,
            user_name=user_name,
            new_data=new_data,
            reason=reason or f"创建指标 {metric.name}"
        )
        
        await db.commit()
        await db.refresh(metric)

        # 指标名称/描述会进 dataset_menu 的 Metrics 行，必须失效目录与门户导航缓存；
        # 指标接口会被推荐/导入逐条循环调用，跳过门户预热避免重复触发全量 LLM 预热
        await AgentConfigProvider.refresh_dataset_menu(warm_up=False)

        # 同步本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset_id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in create_metric: %s", ex)

        return metric

    @staticmethod
    async def get_metrics_by_dataset(db: AsyncSession, dataset_id: int) -> List[MetaMetric]:
        result = await db.execute(
            select(MetaMetric).where(MetaMetric.dataset_id == dataset_id)
        )
        return result.scalars().all()

    @staticmethod
    async def update_metric(db: AsyncSession, metric_id: int, data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> Optional[MetaMetric]:
        # Need dataset_id to mark modified
        res = await db.execute(select(MetaMetric.dataset_id).where(MetaMetric.id == metric_id))
        dataset_id = res.scalar_one_or_none()

        query = update(MetaMetric).where(MetaMetric.id == metric_id).values(**data)
        await db.execute(query)
        
        # Record changelog for metric update
        # Get old data before update
        old_metric_result = await db.execute(select(MetaMetric).where(MetaMetric.id == metric_id))
        old_metric = old_metric_result.scalar_one_or_none()
        
        if old_metric and dataset_id:
            old_data = {
                "name": old_metric.name,
                "display_name": old_metric.display_name,
                "description": old_metric.description,
                "calculation_logic": old_metric.calculation_logic,
                "unit": old_metric.unit,
                "tags": old_metric.tags or []
            }
            
            new_data = {
                "name": data.get('name', old_metric.name),
                "display_name": data.get('display_name', old_metric.display_name),
                "description": data.get('description', old_metric.description),
                "calculation_logic": data.get('calculation_logic', old_metric.calculation_logic),
                "unit": data.get('unit', old_metric.unit),
                "tags": data.get('tags', old_metric.tags or [])
            }
            
            await ChangelogService.log_change(
                db=db,
                resource_type="metric",
                resource_id=str(old_metric.name),
                operation="update",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                new_data=new_data,
                reason=reason or f"更新指标 {old_metric.name}"
            )
        
        if dataset_id:
            await MetadataService._mark_dataset_as_modified(db, dataset_id)
            
        await db.commit()

        # 仅当目标指标确实存在并归属数据集时才失效目录与门户导航缓存；
        # 指标接口会被推荐/导入逐条循环调用，跳过门户预热避免重复触发全量 LLM 预热
        if dataset_id:
            await AgentConfigProvider.refresh_dataset_menu(warm_up=False)

        # 同步本地 Redis 向量
        if dataset_id:
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(dataset_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in update_metric: %s", ex)

        result = await db.execute(select(MetaMetric).where(MetaMetric.id == metric_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def delete_metric(db: AsyncSession, metric_id: int, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None):
        # 1. Get old data BEFORE delete
        old_metric_result = await db.execute(select(MetaMetric).where(MetaMetric.id == metric_id))
        old_metric = old_metric_result.scalar_one_or_none()

        res = await db.execute(select(MetaMetric.dataset_id).where(MetaMetric.id == metric_id))
        dataset_id = res.scalar_one_or_none()

        # 2. Delete
        query = delete(MetaMetric).where(MetaMetric.id == metric_id)
        await db.execute(query)

        # 3. Record changelog (old_metric was fetched BEFORE delete)
        if old_metric:
            old_data = {
                "name": old_metric.name,
                "display_name": old_metric.display_name,
                "description": old_metric.description,
                "calculation_logic": old_metric.calculation_logic,
                "unit": old_metric.unit,
                "tags": old_metric.tags or []
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="metric",
                resource_id=str(old_metric.name),
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason or f"删除指标 {old_metric.name}"
            )

        if dataset_id:
            await MetadataService._mark_dataset_as_modified(db, dataset_id)

        await db.commit()

        # 仅当目标指标确实存在并归属数据集时才失效目录与门户导航缓存；
        # 指标接口会被推荐/导入逐条循环调用，跳过门户预热避免重复触发全量 LLM 预热
        if dataset_id:
            await AgentConfigProvider.refresh_dataset_menu(warm_up=False)

        # 同步本地 Redis 向量
        if dataset_id:
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(dataset_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in delete_metric: %s", ex)

    @staticmethod
    async def batch_delete_metrics(db: AsyncSession, metric_ids: List[int], user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> int:
        """
        批量删除业务指标。
        """
        if not metric_ids:
            return 0

        # 1. 批量查询待删除指标
        old_metrics_result = await db.execute(select(MetaMetric).where(MetaMetric.id.in_(metric_ids)))
        old_metrics = old_metrics_result.scalars().all()

        dataset_ids = set()
        for old_metric in old_metrics:
            if old_metric.dataset_id:
                dataset_ids.add(old_metric.dataset_id)
            old_data = {
                "name": old_metric.name,
                "display_name": old_metric.display_name,
                "description": old_metric.description,
                "calculation_logic": old_metric.calculation_logic,
                "unit": old_metric.unit,
                "tags": old_metric.tags or []
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="metric",
                resource_id=str(old_metric.name),
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason or f"批量删除指标 {old_metric.name}"
            )

        # 2. 执行批量删除
        query = delete(MetaMetric).where(MetaMetric.id.in_(metric_ids))
        await db.execute(query)

        for d_id in dataset_ids:
            await MetadataService._mark_dataset_as_modified(db, d_id)

        await db.commit()

        # 仅当实际删除了指标时才失效目录与门户导航缓存；
        # 指标接口会被推荐/导入逐条循环调用，跳过门户预热避免重复触发全量 LLM 预热
        if old_metrics:
            await AgentConfigProvider.refresh_dataset_menu(warm_up=False)

        # 同步本地 Redis 向量
        for d_id in dataset_ids:
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(d_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in batch_delete_metrics: %s", ex)

        return len(old_metrics)

    # --- Relationships CRUD ---

    @staticmethod
    async def create_relationship(db: AsyncSession, dataset_id: int, data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> MetaRelationship:
        """Upsert relationship by natural key (source, target, join_condition).

        Re-import of the same YAML / AI preview must not accumulate duplicate edges.
        """
        source_table_id = int(data["source_table_id"])
        target_table_id = int(data["target_table_id"])
        join_condition = str(data.get("join_condition") or "").strip() or "1=1"
        join_type = str(data.get("join_type") or "LEFT").strip() or "LEFT"
        description = data.get("description")

        existing_result = await db.execute(
            select(MetaRelationship)
            .where(
                MetaRelationship.source_table_id == source_table_id,
                MetaRelationship.target_table_id == target_table_id,
                func.lower(MetaRelationship.join_condition) == join_condition.lower(),
            )
            .order_by(MetaRelationship.id.asc())
        )
        existing_rel = existing_result.scalars().first()

        if existing_rel:
            existing_rel.join_condition = join_condition
            existing_rel.join_type = join_type
            if description is not None:
                existing_rel.description = description
            await MetadataService._mark_dataset_as_modified(db, dataset_id)
            await ChangelogService.log_change(
                db=db,
                resource_type="relationship",
                resource_id=str(existing_rel.id),
                operation="update",
                user_id=user_id,
                user_name=user_name,
                new_data={
                    "source_table_id": existing_rel.source_table_id,
                    "target_table_id": existing_rel.target_table_id,
                    "join_condition": existing_rel.join_condition,
                    "join_type": existing_rel.join_type,
                    "description": existing_rel.description,
                },
                reason=reason or f"更新关系 {source_table_id}->{target_table_id}",
            )
            await db.commit()
            await db.refresh(existing_rel)
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(dataset_id)
            except Exception as ex:
                logger.warning(
                    "[Local Redis Sync] Failed to trigger sync in create_relationship (existing): %s",
                    ex,
                )
            return existing_rel

        rel = MetaRelationship(
            source_table_id=source_table_id,
            target_table_id=target_table_id,
            join_condition=join_condition,
            join_type=join_type,
            description=description,
        )
        db.add(rel)
        await db.flush()  # 先 flush 获取自增 ID，避免 changelog resource_id 为 None
        await MetadataService._mark_dataset_as_modified(db, dataset_id)
        
        # Record changelog for relationship creation
        new_data = {
            "source_table_id": rel.source_table_id,
            "target_table_id": rel.target_table_id,
            "join_condition": rel.join_condition,
            "join_type": rel.join_type,
            "description": rel.description
        }
        
        await ChangelogService.log_change(
            db=db,
            resource_type="relationship",
            resource_id=str(rel.id),
            operation="create",
            user_id=user_id,
            user_name=user_name,
            new_data=new_data,
            reason=reason or f"创建关系 {rel.source_table_id}->{rel.target_table_id}"
        )
        
        await db.commit()
        await db.refresh(rel)

        # 同步本地 Redis 向量
        try:
            from app.services.ai.metadata_index_service import MetadataIndexService
            await MetadataIndexService.sync_local_redis_vector(dataset_id)
        except Exception as ex:
            logger.warning("[Local Redis Sync] Failed to trigger sync in create_relationship: %s", ex)

        return rel

    @staticmethod
    async def get_relationships_by_dataset(db: AsyncSession, dataset_id: int) -> List[MetaRelationship]:
        # Find all relationships where source OR target table belongs to this dataset
        # This requires a JOIN
        
        # 1. Get Table IDs in this dataset
        stmt = select(MetaTable.id).where(MetaTable.dataset_id == dataset_id)
        result = await db.execute(stmt)
        table_ids = result.scalars().all()
        
        if not table_ids:
            return []
            
        # 2. Find relations
        stmt = select(MetaRelationship).options(
            selectinload(MetaRelationship.source_table),
            selectinload(MetaRelationship.target_table),
        ).where(
            (MetaRelationship.source_table_id.in_(table_ids)) |
            (MetaRelationship.target_table_id.in_(table_ids))
        )
        result = await db.execute(stmt)
        return result.scalars().all()

    @staticmethod
    async def update_relationship(db: AsyncSession, rel_id: int, data: dict, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> Optional[MetaRelationship]:
        # Find dataset_id and old data
        res = await db.execute(
            select(MetaTable.dataset_id)
            .join(MetaRelationship, MetaTable.id == MetaRelationship.source_table_id)
            .where(MetaRelationship.id == rel_id)
        )
        dataset_id = res.scalar_one_or_none()

        # Get old data BEFORE update
        old_rel_result = await db.execute(select(MetaRelationship).where(MetaRelationship.id == rel_id))
        old_rel = old_rel_result.scalar_one_or_none()
        old_data = None
        if old_rel:
            old_data = {
                "source_table_id": old_rel.source_table_id,
                "target_table_id": old_rel.target_table_id,
                "join_condition": old_rel.join_condition,
                "join_type": old_rel.join_type,
                "description": old_rel.description
            }

        query = update(MetaRelationship).where(MetaRelationship.id == rel_id).values(**data)
        await db.execute(query)

        # Record changelog
        if old_data:
            new_data = {
                "source_table_id": data.get("source_table_id", old_rel.source_table_id),
                "target_table_id": data.get("target_table_id", old_rel.target_table_id),
                "join_condition": data.get("join_condition", old_rel.join_condition),
                "join_type": data.get("join_type", old_rel.join_type),
                "description": data.get("description", old_rel.description)
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="relationship",
                resource_id=str(rel_id),
                operation="update",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                new_data=new_data,
                reason=reason or f"更新关系 {rel_id}"
            )

        if dataset_id:
            await MetadataService._mark_dataset_as_modified(db, dataset_id)

        await db.commit()

        # 同步本地 Redis 向量
        if dataset_id:
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(dataset_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in update_relationship: %s", ex)

        result = await db.execute(select(MetaRelationship).where(MetaRelationship.id == rel_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def delete_relationship(db: AsyncSession, rel_id: int, user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None):
        # 1. Get old data and dataset_id BEFORE delete
        res = await db.execute(
            select(MetaTable.dataset_id)
            .join(MetaRelationship, MetaTable.id == MetaRelationship.source_table_id)
            .where(MetaRelationship.id == rel_id)
        )
        dataset_id = res.scalar_one_or_none()

        old_rel_result = await db.execute(select(MetaRelationship).where(MetaRelationship.id == rel_id))
        old_rel = old_rel_result.scalar_one_or_none()

        # 2. Delete
        query = delete(MetaRelationship).where(MetaRelationship.id == rel_id)
        await db.execute(query)

        # 3. Record changelog
        if old_rel:
            old_data = {
                "source_table_id": old_rel.source_table_id,
                "target_table_id": old_rel.target_table_id,
                "join_condition": old_rel.join_condition,
                "join_type": old_rel.join_type,
                "description": old_rel.description
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="relationship",
                resource_id=str(rel_id),
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason or f"删除关系 {rel_id}"
            )

        if dataset_id:
            await MetadataService._mark_dataset_as_modified(db, dataset_id)

        await db.commit()

        # 同步本地 Redis 向量
        if dataset_id:
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(dataset_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in delete_relationship: %s", ex)

    @staticmethod
    async def batch_delete_relationships(db: AsyncSession, rel_ids: List[int], user_id: Optional[int] = None, user_name: Optional[str] = None, reason: Optional[str] = None) -> int:
        """
        批量删除实体关系。
        """
        if not rel_ids:
            return 0

        # 1. 批量查询关联关系与其归属的 dataset_id
        res = await db.execute(
            select(MetaRelationship.id, MetaTable.dataset_id)
            .join(MetaTable, MetaTable.id == MetaRelationship.source_table_id)
            .where(MetaRelationship.id.in_(rel_ids))
        )
        rel_dataset_map = {row[0]: row[1] for row in res.all()}

        old_rels_result = await db.execute(select(MetaRelationship).where(MetaRelationship.id.in_(rel_ids)))
        old_rels = old_rels_result.scalars().all()

        dataset_ids = set()
        for old_rel in old_rels:
            d_id = rel_dataset_map.get(old_rel.id)
            if d_id:
                dataset_ids.add(d_id)
            old_data = {
                "source_table_id": old_rel.source_table_id,
                "target_table_id": old_rel.target_table_id,
                "join_condition": old_rel.join_condition,
                "join_type": old_rel.join_type,
                "description": old_rel.description
            }
            await ChangelogService.log_change(
                db=db,
                resource_type="relationship",
                resource_id=str(old_rel.id),
                operation="delete",
                user_id=user_id,
                user_name=user_name,
                old_data=old_data,
                reason=reason or f"批量删除关系 {old_rel.id}"
            )

        # 2. 执行批量删除
        query = delete(MetaRelationship).where(MetaRelationship.id.in_(rel_ids))
        await db.execute(query)

        for d_id in dataset_ids:
            await MetadataService._mark_dataset_as_modified(db, d_id)

        await db.commit()

        # 同步本地 Redis 向量
        for d_id in dataset_ids:
            try:
                from app.services.ai.metadata_index_service import MetadataIndexService
                await MetadataIndexService.sync_local_redis_vector(d_id)
            except Exception as ex:
                logger.warning("[Local Redis Sync] Failed to trigger sync in batch_delete_relationships: %s", ex)

        return len(old_rels)

    # --- 跨数据集关联 ---

    @staticmethod
    async def get_cross_dataset_related_tables(
        db: AsyncSession,
        source_table_ids: list[int],
    ) -> list[MetaTable]:
        """查询给定表集合中，存在跨数据集关联的目标表列表（去重）。

        逻辑：
        1. 查询以 source_table_ids 为 source 的所有 Relationship
        2. 取出 target_table_id
        3. 过滤掉目标表与源表在同一数据集的情况（同数据集关联不需要补全）
        4. 返回跨数据集目标表的 MetaTable 对象（eager load columns/dataset）
        """
        if not source_table_ids:
            return []

        # 1. 找出以这些表为 source 的所有 relationship
        rels_stmt = select(MetaRelationship).where(
            MetaRelationship.source_table_id.in_(source_table_ids)
        )
        rels_result = await db.execute(rels_stmt)
        rels = rels_result.scalars().all()

        if not rels:
            return []

        # 也找以这些表为 target 的（双向）
        rels_stmt2 = select(MetaRelationship).where(
            MetaRelationship.target_table_id.in_(source_table_ids)
        )
        rels_result2 = await db.execute(rels_stmt2)
        rels2 = rels_result2.scalars().all()

        # 汇总所有关联的对端 table_id
        all_related_ids: set[int] = set()
        for rel in rels:
            all_related_ids.add(rel.target_table_id)
        for rel in rels2:
            all_related_ids.add(rel.source_table_id)

        # 排除自身
        all_related_ids -= set(source_table_ids)
        if not all_related_ids:
            return []

        # 2. 查询这些目标表对象
        target_tables_stmt = select(MetaTable).options(
            selectinload(MetaTable.columns),
            selectinload(MetaTable.dataset),
        ).where(MetaTable.id.in_(all_related_ids))
        target_result = await db.execute(target_tables_stmt)
        target_tables = target_result.scalars().all()

        # 3. 过滤掉与所有 source 表同数据集的（只保留跨数据集的）
        source_tables_stmt = select(MetaTable).where(MetaTable.id.in_(source_table_ids))
        source_result = await db.execute(source_tables_stmt)
        source_tables = source_result.scalars().all()
        source_dataset_ids = {t.dataset_id for t in source_tables}

        cross_dataset_tables = [
            t for t in target_tables
            if t.dataset_id not in source_dataset_ids
        ]

        return cross_dataset_tables

    @staticmethod
    async def get_all_tables_with_dataset(
        db: AsyncSession,
        user_id: Optional[int] = None,
        is_admin: bool = False,
    ) -> list[dict]:
        """返回所有有权限数据集的所有表，按数据集分组，供前端跨数据集表选择器使用。

        返回格式：
        [
          {
            "dataset_id": 1,
            "dataset_name": "hr_data",
            "display_name": "HR 人员数据",
            "tables": [
              {"id": 10, "physical_name": "employees", "term": "员工信息表"}
            ]
          }
        ]
        """
        datasets = await MetadataService.search_datasets(
            db,
            query=None,
            user_id=user_id,
            is_admin=is_admin,
            status=1,
        )

        dataset_ids = [ds.id for ds in datasets]
        if not dataset_ids:
            return []

        # 一次 IN 查询取回所有权限内数据集的表 + 嵌套列，避免逐数据集循环（N+1）。
        tables_stmt = (
            select(MetaTable)
            .where(
                MetaTable.dataset_id.in_(dataset_ids),
                MetaTable.status == 1,
            )
            .options(selectinload(MetaTable.columns))
            .order_by(MetaTable.dataset_id, MetaTable.id)
        )
        tables_result = await db.execute(tables_stmt)
        tables = tables_result.scalars().all()

        # 内存按 dataset_id 分组，保持数据集顺序与 search_datasets 返回一致。
        tables_by_dataset: dict[int, list[MetaTable]] = {}
        for t in tables:
            tables_by_dataset.setdefault(t.dataset_id, []).append(t)

        result = []
        for ds in datasets:
            ds_tables = tables_by_dataset.get(ds.id, [])
            result.append({
                "dataset_id": ds.id,
                "dataset_name": ds.name,
                "display_name": ds.display_name or ds.name,
                "tables": [
                    {
                        "id": t.id,
                        "physical_name": t.physical_name,
                        "term": t.term or t.physical_name,
                        "columns": [
                            {
                                "physical_name": col.physical_name,
                                "term": col.term or col.physical_name,
                            }
                            for col in t.columns
                        ]
                    }
                    for t in ds_tables
                ],
            })
        return result

    # --- YAML Export Logic ---

    @staticmethod
    async def build_dataset_schema_chunk_contents(
        db: AsyncSession,
        dataset_id: int,
        table_names: Optional[List[str]] = None,
    ) -> List[str]:
        """按单表/指标块生成与向量索引一致的 YAML 正文列表。支持按 table_names 过滤。"""
        from app.services.config_service import ConfigService
        from app.services.metadata_rag_service import MetadataRagService

        dataset = await MetadataService.get_dataset_by_id(db, dataset_id, is_admin=True)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        ds_source = dataset.data_source
        if not ds_source:
            ds_source = await ConfigService.get("external_sql_data_source", default="default_clickhouse")

        relationships = await MetadataService.get_relationships_by_dataset(db, dataset_id)
        # 显式区分「不传」与「传空」：空列表表示一张表都不可见（fail-closed），
        # 不能因为 `if table_names` 为假就退回「不过滤」——那会把表级收窄变成放行。
        selected_table_set = set(table_names) if table_names is not None else None

        chunks: List[str] = []
        for table in dataset.tables:
            if hasattr(table, "status") and table.status != 1:
                continue
            if selected_table_set is not None and table.physical_name not in selected_table_set:
                continue

            filtered_relationships = relationships
            if selected_table_set is not None:
                filtered_relationships = [
                    r for r in relationships
                    if getattr(getattr(r, "source_table", None), "physical_name", None) in selected_table_set
                    and getattr(getattr(r, "target_table", None), "physical_name", None) in selected_table_set
                ]

            chunks.append(
                MetadataRagService.render_table_schema_yaml(
                    dataset,
                    table,
                    filtered_relationships,
                    data_source=ds_source,
                )
            )

        metrics_yaml = MetadataRagService.render_metrics_schema_yaml(dataset, data_source=ds_source)
        if metrics_yaml:
            chunks.append(metrics_yaml)
        return chunks

    @staticmethod
    async def export_dataset_yaml(
        db: AsyncSession,
        dataset_id: int,
        table_names: Optional[List[str]] = None,
    ) -> str:
        """
        Export the entire dataset or selected tables as formatted schema chunks for LLM/RAG (canonical table YAML).
        """
        from app.services.schema_chunk_format import format_schema_chunk

        raw_chunks = await MetadataService.build_dataset_schema_chunk_contents(
            db, dataset_id, table_names=table_names
        )
        formatted: List[str] = []
        for index, content in enumerate(raw_chunks, start=1):
            piece = format_schema_chunk(index, content)
            if piece:
                formatted.append(piece)
        return "\n\n".join(formatted)

    @staticmethod
    async def recommend_column_semantic(
        db: AsyncSession,
        dataset_id: int,
        table_name: str,
        column_name: str,
        physical_type: Optional[str] = None,
        current_term: Optional[str] = None,
        current_description: Optional[str] = None,
        with_samples: bool = True,
    ) -> Dict[str, Any]:
        """为数据集指定表中的某个字段推荐中文语义信息（Term、Description、Synonyms）。

        规则：
        1. 若物理数据源未配置、表在物理库不存在或字段在源表中不存在，返回 physical_exists=False 与明确提示。
        2. 若字段存在，获取物理原生类型、原生注释、3 条真实采样数据与同表其他字段中文术语。
        3. 调用大模型进行语义推断，返回建议结果供管理员确认与回填。
        """
        table_name = (table_name or "").strip()
        column_name = (column_name or "").strip()

        stmt = select(MetaDataset).where(MetaDataset.id == dataset_id)
        dataset = (await db.execute(stmt)).scalars().first()
        if not dataset:
            raise ValueError(f"数据集不存在: ID {dataset_id}")

        data_source = dataset.data_source or ""
        dataset_name = dataset.name

        # ── 1. 探测物理库存在性、原生类型与注释 ──
        if not data_source:
            return {
                "dataset_id": dataset_id,
                "dataset_name": dataset_name,
                "table_name": table_name,
                "column_name": column_name,
                "physical_exists": False,
                "physical_type": None,
                "comment": None,
                "sample_values": [],
                "current_term": current_term,
                "current_description": current_description,
                "term": None,
                "description": None,
                "synonyms": [],
                "llm_succeeded": False,
                "error_message": "该数据集未绑定物理数据源，无法基于源表数据推荐语义",
                "sibling_terms": [],
            }

        from app.services.data_adapter.factory import get_adapter
        from app.services.metadata_drift_service import normalize_column_type

        try:
            adapter = await get_adapter(data_source)
            phys_cols = await adapter.get_columns(table_name=table_name)
        except Exception as ex:
            logger.warning(f"[MetadataService] 读取物理表 {table_name} 失败: {ex}")
            return {
                "dataset_id": dataset_id,
                "dataset_name": dataset_name,
                "table_name": table_name,
                "column_name": column_name,
                "physical_exists": False,
                "physical_type": None,
                "comment": None,
                "sample_values": [],
                "current_term": current_term,
                "current_description": current_description,
                "term": None,
                "description": None,
                "synonyms": [],
                "llm_succeeded": False,
                "error_message": f"物理数据源中未找到数据表 '{table_name}' 或连接失败: {str(ex)}",
                "sibling_terms": [],
            }

        matched_col = None
        col_name_lower = column_name.lower()
        for pc in (phys_cols or []):
            if str(pc.get("name") or "").lower().strip() == col_name_lower:
                matched_col = pc
                break

        if not matched_col:
            return {
                "dataset_id": dataset_id,
                "dataset_name": dataset_name,
                "table_name": table_name,
                "column_name": column_name,
                "physical_exists": False,
                "physical_type": None,
                "comment": None,
                "sample_values": [],
                "current_term": current_term,
                "current_description": current_description,
                "term": None,
                "description": None,
                "synonyms": [],
                "llm_succeeded": False,
                "error_message": f"物理数据表 '{table_name}' 中不存在字段 '{column_name}'，无法基于源表推荐语义",
                "sibling_terms": [],
            }

        # 匹配到物理列
        raw_type = matched_col.get("type")
        norm_type = normalize_column_type(raw_type or physical_type)
        comment = str(matched_col.get("comment") or "").strip()

        # ── 2. 收集同表已有字段的中文术语（上下文） ──
        sibling_terms: List[str] = []
        meta_table_stmt = (
            select(MetaTable)
            .options(selectinload(MetaTable.columns))
            .where(
                MetaTable.dataset_id == dataset_id,
                func.lower(MetaTable.physical_name) == table_name.lower(),
            )
        )
        meta_table = (await db.execute(meta_table_stmt)).scalars().first()
        if meta_table and meta_table.columns:
            for c in meta_table.columns:
                if c.physical_name and c.physical_name.lower() != col_name_lower:
                    if c.term and c.term != c.physical_name:
                        sibling_terms.append(f"{c.physical_name}={c.term}")

        # ── 3. 读取该字段采样数据（至多 3 条） ──
        sample_values: List[Any] = []
        if with_samples and adapter:
            try:
                from app.services.sql_query_execution_service import dialect_from_data_source
                from app.services.metadata_drift_service import build_sample_sql

                sql_dialect = dialect_from_data_source(data_source)
                # 标识符统一安全引用，避免字符串拼接注入
                sample_sql = build_sample_sql(sql_dialect, column_name, table_name)
                res = await adapter.execute_sql(sample_sql, {}) if sample_sql else {"items": []}
                items = res.get("items") or []
                for row in items[:3]:
                    if row and len(row) > 0 and row[0] is not None:
                        sample_values.append(row[0])
            except Exception as ex:
                logger.debug(f"[MetadataService] 字段语义推荐采样失败，降级为无采样: {ex}")

        # ── 4. 调用 LLM 推断高质量语义 ──
        term = ""
        description = ""
        synonyms: List[str] = []
        llm_succeeded = False
        error_msg = None

        try:
            from app.services.metadata_drift_service import MetadataDriftService

            llm = await AgentConfigProvider.get_configured_llm(streaming=False)
            term, description, synonyms, llm_succeeded, error_msg = (
                await MetadataDriftService._call_llm_for_new_column_semantic(
                    llm=llm,
                    dataset_name=dataset_name,
                    data_source=data_source,
                    table_name=table_name,
                    column_name=column_name,
                    physical_type=norm_type,
                    comment=comment or None,
                    sibling_terms=sibling_terms,
                    sample_values=sample_values,
                )
            )
        except Exception as ex:
            error_msg = str(ex)[:300]
            logger.warning(f"[MetadataService] 推荐字段语义调用 LLM 失败: {ex}", exc_info=True)

        # 兜底：如果 LLM 失败，但物理库有注释，优先采用物理注释
        if not term and comment and comment.lower() != col_name_lower:
            term = comment
            description = comment
            llm_succeeded = True

        return {
            "dataset_id": dataset_id,
            "dataset_name": dataset_name,
            "table_name": table_name,
            "column_name": column_name,
            "physical_exists": True,
            "physical_type": norm_type,
            "comment": comment or None,
            "sample_values": sample_values,
            "current_term": current_term,
            "current_description": current_description,
            "term": term or None,
            "description": description or None,
            "synonyms": synonyms,
            "llm_succeeded": llm_succeeded,
            "error_message": error_msg,
            "sibling_terms": sibling_terms,
        }
