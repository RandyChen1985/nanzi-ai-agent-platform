"""目录用户同步：批量建号 / 仅更新资料 / 存量来源归位。

三条硬规则：
  - refresh 模式**绝不动** role / password_hash / status / dept_code / org_path，
    只覆盖 real_name / email / extra_data / remark 里的 OU 文本；
  - 部门只写备注文本，不改挂靠（dept_code 只能由 DepartmentService 维护）；
  - 保护账号全链路跳过，并在结果里回报 skipped: protected。

为什么调用方要拿到逐人结果：只回「成功 2 人」时，管理员没法知道
谁被跳过了、为什么跳过 —— 而「为什么我的账号没同步进来」正是最常见的提问。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func, select

from app.core.orm import AsyncSessionLocal
from app.models.user import (
    AUTH_SOURCE_LDAP,
    AUTH_SOURCE_LOCAL,
    USER_STATUS_ENABLED,
    User,
)
from app.services.auth_service import AuthService
from app.services.ldap_config import LdapConfig, load_ldap_config
from app.models.sync_log import SYNC_SOURCE_LDAP
from app.services.ldap_service import (
    LIST_USERS_LIMIT,
    LdapError,
    LdapService,
    LdapUser,
    map_user_fields,
)
from app.services.sync_log_service import SyncLogService

logger = logging.getLogger(__name__)


def _sync_mode_of(
    create_names: Optional[List[str]], refresh_names: Optional[List[str]]
) -> str:
    """把三态入参折成日志里的一种模式标签。

    None = 该侧全量、[] = 该侧不处理、名单 = 只处理这些人。
    """
    has_create = create_names is None or bool(create_names)
    has_refresh = refresh_names is None or bool(refresh_names)
    if has_create and has_refresh:
        return "both"
    return "create" if has_create else "refresh"


def _sync_detail_of(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """只把失败明细与跳过原因存进 detail —— 列表页用不到，展开某一行时才读。"""
    failures = [
        {
            "user_name": str(item.get("user_name") or ""),
            "reason": str(item.get("reason") or ""),
            "detail": str(item.get("detail") or "")[:300],
        }
        for item in (result.get("failed") or [])
        if isinstance(item, dict)
    ]
    skipped_reasons: Dict[str, int] = {}
    for item in result.get("skipped") or []:
        if isinstance(item, dict):
            key = str(item.get("reason") or "unknown")
            skipped_reasons[key] = skipped_reasons.get(key, 0) + 1
    warnings = [
        {"code": str(w.get("code") or ""), "message": str(w.get("message") or "")[:300]}
        for w in (result.get("warnings") or [])
        if isinstance(w, dict)
    ]
    truncated = bool(result.get("truncated"))
    if not (failures or skipped_reasons or warnings or truncated):
        return None
    return {
        "failures": failures[:200],
        "skipped_by_reason": skipped_reasons,
        "warnings": warnings,
        # 目录超上限时不能只留在日志里：定时同步没有前端，靠这条明细可查
        "truncated": truncated,
    }


class LdapSyncService:
    # ---------------------------------------------------------- 目录读取

    @staticmethod
    async def _load_directory(
        cfg: LdapConfig, names: Optional[Iterable[str]] = None
    ) -> Tuple[List[LdapUser], bool]:
        """拉目录用户。给了 names 就只保留这些登录名（大小写不敏感）。

        返回 (用户列表, 是否触达单次拉取上限)。截断标志必须原样带出去 ——
        按名单过滤后的数量看不出目录本身被截断，名单里排在 5000 之外的人
        会被静默漏掉。
        """
        users, truncated = await LdapService.list_users(cfg)
        if not names:
            return users, truncated
        wanted = {str(n).strip().lower() for n in names if str(n).strip()}
        out: List[LdapUser] = []
        for user in users:
            mapped = map_user_fields(cfg, user)
            if mapped["user_name"] in wanted:
                out.append(user)
        return out, truncated

    # -------------------------------------------------------------- 同步

    @staticmethod
    async def sync(
        *,
        create_names: Optional[List[str]] = None,
        refresh_names: Optional[List[str]] = None,
        role_ids: Optional[List[int]] = None,
        dry_run: bool = False,
        trigger: str = "manual",
        operator: str = "",
    ) -> Dict[str, Any]:
        """执行同步。

        create_names / refresh_names 为 None 表示「这一侧全量」，
        空列表表示「这一侧不处理」—— 定时任务依赖这个语义。
        """
        cfg = await load_ldap_config()
        started_at = time.monotonic()
        result: Dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "skipped": [],
            "failed": [],
            "dry_run": dry_run,
            # 目录返回达 5000 上限时置 True：超出部分既不同步也不报错，
            # 不标出来会变成「同步成功但少了一批人」的静默事故。
            "truncated": False,
            "directory_limit": LIST_USERS_LIMIT,
            # 配置层面的提醒（不是单条失败）：例如「目录有 N 条，但字段映射的
            # user_name 一个都没取到」—— 这种会静默空转，必须显式说出来。
            "warnings": [],
        }

        # 两侧各自是**三态**语义，定时任务与手动同步共用：
        #   None  → 该侧全量（目录里所有人）
        #   []    → 该侧不处理
        #   [..]  → 只处理这些登录名
        # 之前写成「is not None or == []」，结果 None（全量）反而被跳过，
        # 定时同步永远不建新人；而 [] 又被 `or None` 翻成全量，方向正好反了。
        # None = 全量（允许）；[] = 不处理（不允许）；[..] = 指定名单（允许）
        allow_create = create_names is None or bool(create_names)
        allow_refresh = refresh_names is None or bool(refresh_names)

        targets: List[LdapUser] = []
        truncated = False

        if allow_create and allow_refresh and not create_names and not refresh_names:
            # 两侧都要全量（定时任务 scope=both 的常态）：拉一次就够。
            # 分别拉会把整个目录扫两遍，5000 人的域上就是双倍目录往返。
            targets, truncated = await LdapSyncService._load_directory(cfg, None)
        else:
            if allow_create:
                create_users, create_truncated = await LdapSyncService._load_directory(
                    cfg, create_names if create_names else None
                )
                targets += create_users
                truncated = truncated or create_truncated

            if allow_refresh:
                refresh_pool, refresh_truncated = await LdapSyncService._load_directory(
                    cfg, refresh_names if refresh_names else None
                )
                truncated = truncated or refresh_truncated
                seen = {map_user_fields(cfg, u)["user_name"] for u in targets}
                for user in refresh_pool:
                    if map_user_fields(cfg, user)["user_name"] not in seen:
                        targets.append(user)

        if truncated:
            # 截断时明确告知，不要让人看到「同步成功 0 变更」还不知道为什么
            logger.warning(
                "LDAP 目录返回达上限 %s，超出部分不会被同步: %s",
                LIST_USERS_LIMIT,
                cfg.base_dn,
            )
            result["truncated"] = True

        # 业务角色的授权对象：只收集真正建号/刷新成功、且不是保护账号的名字。
        # 之前直接拿「全部 targets」授权，只要目录里有人叫 admin、
        # 这次又带了 role_ids，内置超管就会被静默授予这批业务角色。
        granted_names: List[str] = []

        # 空转诊断：目录明明有人，但一个都没进 targets —— 绝大多数是字段映射里的
        # user_name 指向了本目录不存在的属性（如 AD 的 sAMAccountName 用在 OpenLDAP
        # 上），所有人映射出的登录名都是空，过滤后自然一条不剩。
        # 不解释的话，管理员只看到「同步成功、0 变更」。
        if not targets and (allow_create or allow_refresh):
            try:
                everything, _ = await LdapSyncService._load_directory(cfg, None)
            except LdapError:
                everything = []
            if everything:
                usable = sum(1 for u in everything if map_user_fields(cfg, u)["user_name"])
                if usable == 0:
                    result["warnings"].append(
                        {
                            "code": "no_mappable_user_name",
                            "message": (
                                f"目录里有 {len(everything)} 个对象，但字段映射的 user_name "
                                f"（当前指向 {cfg.search_attr()}）没有取到任何登录名。"
                                f"请检查该属性在本目录是否存在（OpenLDAP 通常是 uid，AD 是 sAMAccountName）"
                            ),
                        }
                    )
                elif create_names or refresh_names:
                    result["warnings"].append(
                        {
                            "code": "names_not_in_directory",
                            "message": (
                                f"勾选的人不在当前检索范围里：目录有 {len(everything)} 个对象、"
                                f"{usable} 个能映射出登录名。请检查用户过滤器与根 DN"
                            ),
                        }
                    )

        async with AsyncSessionLocal() as session:
            for ldap_user in targets:
                fields = map_user_fields(cfg, ldap_user)
                name = fields["user_name"]
                if not name:
                    result["failed"].append({"user_name": "", "reason": "empty_user_name"})
                    continue
                if cfg.is_protected(name):
                    result["skipped"].append({"user_name": name, "reason": "protected"})
                    continue

                existing = (
                    await session.execute(
                        select(User).where(func.lower(User.user_name) == name)
                    )
                ).scalar_one_or_none()

                if existing is None:
                    if not allow_create:
                        # 只刷新模式：目录里有、平台没有的人不建号
                        result["skipped"].append(
                            {"user_name": name, "reason": "not_created_here"}
                        )
                        continue
                    if dry_run:
                        result["created"] += 1
                        continue
                    try:
                        await AuthService._create_ldap_user(session, cfg, fields)
                        result["created"] += 1
                        granted_names.append(name)
                    except Exception as exc:  # noqa: BLE001
                        await session.rollback()
                        logger.warning("LDAP 同步建号失败: user=%s err=%r", name, exc)
                        result["failed"].append(
                            {"user_name": name, "reason": "create_failed"}
                        )
                    continue

                if not allow_refresh:
                    # 只建号模式：已存在的人不动
                    result["skipped"].append(
                        {"user_name": name, "reason": "already_exists"}
                    )
                    continue

                try:
                    changed = await LdapSyncService._refresh_profile(session, existing, fields)
                    if not changed:
                        result["skipped"].append({"user_name": name, "reason": "no_change"})
                        continue
                    if dry_run:
                        result["updated"] += 1
                        continue
                    await session.commit()
                    result["updated"] += 1
                    granted_names.append(name)
                except Exception as exc:  # noqa: BLE001
                    # 单人失败不能中断整批：目录 200 人、跑到第 150 人撞邮箱唯一索引时，
                    # 前 149 人已 commit 无法回滚，整批结果却会随异常丢失，
                    # 管理员不知道该给谁补跑。
                    await session.rollback()
                    logger.warning("LDAP refresh 失败: user=%s err=%s", name, exc)
                    result["failed"].append(
                        {"user_name": name, "reason": "refresh_failed", "detail": str(exc)[:200]}
                    )

            if role_ids and not dry_run and granted_names:
                invalid = await LdapSyncService._assign_business_roles(
                    session, granted_names, role_ids
                )
                if invalid:
                    result["failed"].append(
                        {"user_name": "", "reason": "invalid_role_ids", "detail": invalid}
                    )

        logger.info(
            "LDAP 同步完成: created=%s updated=%s skipped=%s failed=%s dry_run=%s",
            result["created"], result["updated"], len(result["skipped"]),
            len(result["failed"]), dry_run,
        )

        # 落同步日志（旁路）：dry_run 是预览、不算一次真实同步，不记。
        # 定时任务没有任何前端在场，不落库等于「跑了但没人知道」。
        if not dry_run:
            await SyncLogService.record(
                source=SYNC_SOURCE_LDAP,
                trigger=trigger,
                mode=_sync_mode_of(create_names, refresh_names),
                created=result["created"],
                updated=result["updated"],
                skipped=len(result["skipped"]),
                failed=len(result["failed"]),
                duration_ms=int((time.monotonic() - started_at) * 1000),
                operator=operator or ("system" if trigger == "schedule" else ""),
                detail=_sync_detail_of(result),
            )
        return result

    @staticmethod
    async def _refresh_profile(session, user: User, fields: Dict[str, Any]) -> bool:
        """只更新资料。返回是否有改动。"""
        changed = False
        if fields.get("real_name") and user.real_name != fields["real_name"]:
            user.real_name = fields["real_name"]
            changed = True
        if fields.get("email") and (user.email or "").lower() != (fields["email"] or "").lower():
            taken = await AuthService.is_user_email_taken(
                fields["email"], exclude_user_id=user.id, db=session
            )
            if not taken:
                user.email = fields["email"]
                changed = True
        # 备注：只在「本地为空」或「本地是同步写的」时才覆盖。
        #
        # remark 默认映射到 DN 解析出的 OU 路径（`LDAP Sync: 技术中心 / 研发部`）。
        # 无条件覆盖会把管理员手写的备注冲掉（如「外包人员，2026-12 到期」）；
        # 但完全不覆盖又会让 OU 变更同步不过来。折中：认前缀 ——
        # 本地备注只要不是同步写的，就视为人管，不碰。
        SYNC_PREFIX = "LDAP Sync"
        current_remark = (user.remark or "").strip()
        if (
            fields.get("remark")
            and user.remark != fields["remark"]
            and (not current_remark or current_remark.startswith(SYNC_PREFIX))
        ):
            user.remark = fields["remark"]
            changed = True
        if fields.get("extra_data"):
            try:
                current = json.loads(user.extra_data or "{}")
            except (TypeError, ValueError):
                current = {}
            if not isinstance(current, dict):
                current = {}
            merged = {**current, **fields["extra_data"]}
            serialized = json.dumps(merged, ensure_ascii=False)
            if serialized != (user.extra_data or ""):
                user.extra_data = serialized
                changed = True
        return changed

    @staticmethod
    async def _assign_business_roles(
        session, user_names: List[str], role_ids: List[int]
    ) -> List[int]:
        """给已存在的账号补业务角色，返回不存在的 role_id 列表。

        调用方只传「真正处理成功且非保护账号」的名字 —— 这条路径曾经是
        唯一逃过「保护账号全链路跳过」的写入点。
        """
        from app.models.permission import Role, UserRoleRelation

        if not user_names or not role_ids:
            return []

        # 先剔除不存在的角色 ID：直接插会抛外键错误，让整次同步 500
        rows = (
            await session.execute(select(Role.id).where(Role.id.in_(role_ids)))
        ).scalars().all()
        valid_ids = set(rows)
        invalid = [rid for rid in role_ids if rid not in valid_ids]
        role_ids = [rid for rid in role_ids if rid in valid_ids]
        if not role_ids:
            return invalid
        rows = (
            await session.execute(
                select(User.id, User.user_name).where(
                    func.lower(User.user_name).in_([n for n in user_names if n])
                )
            )
        ).fetchall()
        for user_id, _name in rows:
            for role_id in role_ids:
                exists = (
                    await session.execute(
                        select(UserRoleRelation).where(
                            UserRoleRelation.user_id == user_id,
                            UserRoleRelation.role_id == role_id,
                        )
                    )
                ).scalar_one_or_none()
                if exists is None:
                    session.add(UserRoleRelation(user_id=user_id, role_id=role_id))
        await session.commit()
        return invalid

    # ------------------------------------------------------ 存量来源归位

    @staticmethod
    async def retag_legacy(*, dry_run: bool = True) -> Dict[str, Any]:
        """把「目录里存在且本地已开通」的 local 账号的来源标为 ldap。

        目录里没有的（平台手工建的外部账号）一律跳过；保护账号永远跳过。

        **它只修正来源标记**，不改任何登录行为：本地密码与目录密码是两条独立
        通道（D10 修订），标完之后这些账号仍可用本地密码登录。要让某人彻底登不进来，
        请禁用该本地账号。`password_hash` 保留不删，改错了能改回来。
        """
        cfg = await load_ldap_config()
        users, truncated = await LdapService.list_users(cfg)

        dir_names = set()
        for user in users:
            mapped = map_user_fields(cfg, user)
            if mapped["user_name"]:
                dir_names.add(mapped["user_name"])

        would_tag: List[str] = []
        not_in_dir = 0
        skipped: List[Dict[str, str]] = []

        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(User).where(
                        User.auth_source == AUTH_SOURCE_LOCAL, User.status == USER_STATUS_ENABLED
                    )
                )
            ).scalars().all()

            for user in rows:
                name = (user.user_name or "").lower()
                if cfg.is_protected(name):
                    skipped.append({"user_name": name, "reason": "protected"})
                    continue
                if name not in dir_names:
                    # 不再逐个塞进 skipped：214 人时响应会膨胀上千条，
                    # 而前端只需要知道「有多少人不在目录里」。只计数。
                    not_in_dir += 1
                    continue
                would_tag.append(name)
                if not dry_run:
                    user.auth_source = AUTH_SOURCE_LDAP

            if not dry_run and would_tag:
                await session.commit()

        logger.info(
            "LDAP 存量归位: would_tag=%s protected=%s not_in_directory=%s truncated=%s dry_run=%s",
            len(would_tag), len(skipped), not_in_dir, truncated, dry_run,
        )
        return {
            "would_tag": would_tag,
            "skipped": skipped,
            # 不在目录里的人只计数，不逐条返回 —— 214 人时逐条会让响应膨胀上千条，
            # 前端展示的也只是「跳过 N 人」。
            "not_in_directory": not_in_dir,
            "truncated": truncated,
            "directory_limit": LIST_USERS_LIMIT,
            "dry_run": dry_run,
            "tagged": 0 if dry_run else len(would_tag),
        }
