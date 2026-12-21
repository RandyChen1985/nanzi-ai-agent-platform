"""Skill（技能）环境变量可视化绑定服务。

设计原则：
1. 绑定映射严格落库到 ``sys_secret_bindings``（``consumer_type="skill"``，``slot="env:<VAR>"``），
   绝不写入 Skill 磁盘目录，避免导出/分享/发布时泄露私人绑定关系。
2. 平台技能支持两层绑定：管理员配置的全局默认（``bound_by_user_id=""``，仅允许系统级凭据）
   与员工个人的覆盖绑定（``bound_by_user_id=<user_id>``）；个人技能仅允许本人绑定。
3. 禁止绑定高危系统/运行时劫持类环境变量（如 ``LD_PRELOAD``、``PYTHONPATH``、``PATH``、
   ``BASH_ENV``、``NANZI_TICKET_FILE`` 等），防止通过环境变量绑定实现容器劫持。
4. 完整接入 ``skill_rename_service``：Skill 删除 / 下架时清理绑定并写审计，重命名时同步
   ``consumer_id``；历史使用流水 ``sys_secret_usage_logs`` 永久保留可溯源。
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import and_, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.secret import SecretBinding, SecretUserPref, UserSecret
from app.services.secrets import center as secret_center
from app.services.secrets.policy import (
    CONSUMER_SKILL,
    SCOPE_SYSTEM,
    SCRIPT_SCENES,
)
from app.services.skill_credential_audit import _extract_skeleton_paths, _load_catalog

logger = logging.getLogger(__name__)

ENV_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,119}$")

#: 严禁通过 Skill 环境变量绑定覆盖的系统/运行时劫持敏感变量。
FORBIDDEN_BIND_ENV_VARS: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "PWD",
        "OLDPWD",
        "IFS",
        "ENV",
        "BASH_ENV",
        "CDPATH",
        "GLOBIGNORE",
        "PROMPT_COMMAND",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "NODE_OPTIONS",
        "PERL5OPT",
        "RUBYOPT",
        "NANZI_PLATFORM_URL",
        "NANZI_TICKET_FILE",
        "NANZI_CREDENTIAL_STATUS",
    }
)

MAX_SKILL_ENV_BINDINGS = 30


class SkillEnvBindingError(ValueError):
    """Skill 环境变量绑定校验错误（对应 HTTP 400）。"""


class SkillEnvPermissionError(SkillEnvBindingError):
    """无权修改该层绑定或无权访问目标凭据（对应 HTTP 403/404）。"""


def skill_consumer_id(scope: str, skill_id: str) -> str:
    """生成 ``sys_secret_bindings.consumer_id`` 规范标识。"""
    clean_scope = "personal" if scope == "personal" else "global"
    clean_id = str(skill_id or "").strip()
    if not clean_id:
        raise SkillEnvBindingError("技能 ID 不能为空")
    return f"{clean_scope}:{clean_id}"


def format_skill_consumer_label(consumer_id: str) -> str:
    """把 ``global:xxx`` / ``personal:xxx`` 翻译为凭据中心可读名称。"""
    text = str(consumer_id or "").strip()
    if text.startswith("global:"):
        return f"平台技能 · {text[7:]}"
    if text.startswith("personal:"):
        return f"个人技能 · {text[9:]}"
    return f"技能 · {text}" if text else "技能"


def normalize_env_var_name(raw: str) -> str:
    """校验并规范化环境变量名，拒绝非法字符与系统劫持变量。"""
    name = str(raw or "").strip()
    if not name:
        raise SkillEnvBindingError("环境变量名不能为空")
    if not ENV_VAR_NAME_RE.match(name):
        raise SkillEnvBindingError(
            f"环境变量名「{name}」不合法：仅允许字母、数字和下划线，且不能以数字开头"
        )
    if name.upper() in FORBIDDEN_BIND_ENV_VARS:
        raise SkillEnvBindingError(
            f"安全拦截：禁止绑定或覆盖系统保留变量「{name}」"
        )
    return name


async def _load_script_policy_flags(
    db: AsyncSession, *, user_id: str
) -> Tuple[bool, bool]:
    """读取平台策略开关与当前用户偏好开关（与 SecretResolver 同口径）。"""
    platform_allow = False
    try:
        from app.services.secrets.resolver import SecretResolver

        platform_allow, _, _ = await SecretResolver._platform_flags()
    except Exception:  # noqa: BLE001 - 策略表不可读时按保守默认关处理
        logger.warning("[SkillEnvBinding] 读取平台脚本凭据策略开关失败", exc_info=True)
        platform_allow = False

    user_allow = False
    if user_id:
        try:
            row = (
                await db.execute(
                    select(SecretUserPref).where(SecretUserPref.user_id == str(user_id))
                )
            ).scalar_one_or_none()
            user_allow = bool(row.allow_script_env) if row is not None else False
        except Exception:  # noqa: BLE001
            user_allow = False
    return platform_allow, user_allow


async def _describe_binding_secret(
    db: AsyncSession,
    *,
    secret_row: Optional[UserSecret],
    user_id: str,
    dept_code: Optional[str],
    include_all_system: bool,
) -> Dict[str, Any]:
    """构建单条绑定关联凭据的非敏感元数据摘要（绝不返回明文）。"""
    if secret_row is None:
        return {
            "exists": False,
            "secret_key": "",
            "name": "（关联凭据已删除或不可见）",
            "owner_scope": "",
            "value_format": "text",
            "value_template": None,
            "status": "missing",
            "is_inactive": True,
            "script_allowed": False,
            "fields": [],
        }
    status = str(getattr(secret_row, "status", None) or "active")
    expires_at = getattr(secret_row, "expires_at", None)
    is_inactive = status != "active" or (
        isinstance(expires_at, datetime) and expires_at < datetime.utcnow()
    )
    allowed = set(getattr(secret_row, "allowed_scenarios", None) or [])
    script_allowed = bool(allowed & set(SCRIPT_SCENES))
    fmt = str(getattr(secret_row, "value_format", None) or "text")
    fields: List[str] = []
    if fmt == "json":
        try:
            if include_all_system and getattr(secret_row, "owner_scope", None) == SCOPE_SYSTEM:
                struct = await secret_center.describe_value_structure(
                    db, secret_id=str(secret_row.id)
                )
                fields = _extract_skeleton_paths(struct.get("skeleton"))
            else:
                desc = await secret_center.describe_value_fields(
                    db,
                    secret_id=str(secret_row.id),
                    user_id=user_id,
                    dept_code=dept_code,
                )
                raw_fields = desc.get("fields") or []
                leaves = [
                    str(item.get("name") or "")
                    for item in raw_fields
                    if isinstance(item, dict)
                    and item.get("kind") not in {"object", "array"}
                    and item.get("name")
                ]
                fields = leaves or _extract_skeleton_paths(desc.get("skeleton"))
        except Exception:  # noqa: BLE001
            fields = []

    return {
        "exists": True,
        "secret_key": str(getattr(secret_row, "secret_key", "") or ""),
        "name": str(getattr(secret_row, "name", "") or ""),
        "owner_scope": str(getattr(secret_row, "owner_scope", "") or "user"),
        "value_format": fmt,
        "value_template": getattr(secret_row, "value_template", None),
        "status": status,
        "is_inactive": is_inactive,
        "script_allowed": script_allowed,
        "fields": fields,
    }


async def get_skill_env_bindings(
    db: AsyncSession,
    *,
    scope: str,
    skill_id: str,
    user_id: str,
    dept_code: Optional[str] = None,
    can_edit_global: bool = False,
    include_all_system: bool = False,
) -> Dict[str, Any]:
    """查询 Skill 的环境变量绑定视图（按变量名合并个人覆盖与全局默认）。"""
    cid = skill_consumer_id(scope, skill_id)
    is_personal = scope == "personal"

    # 只查属于当前用户或全局默认的绑定，绝不泄露其他用户的个人绑定
    allowed_owners = [str(user_id)] if is_personal else ["", str(user_id)]
    rows = (
        await db.execute(
            select(SecretBinding)
            .where(
                SecretBinding.consumer_type == CONSUMER_SKILL,
                SecretBinding.consumer_id == cid,
                SecretBinding.bound_by_user_id.in_(allowed_owners),
            )
            .order_by(SecretBinding.slot.asc(), SecretBinding.created_at.asc())
        )
    ).scalars().all()

    secret_ids = {str(r.secret_id) for r in rows if r.secret_id}
    secrets_by_id: Dict[str, UserSecret] = {}
    if secret_ids:
        sec_rows = (
            await db.execute(select(UserSecret).where(UserSecret.id.in_(secret_ids)))
        ).scalars().all()
        secrets_by_id = {str(s.id): s for s in sec_rows}

    # 为避免普通用户通过全局绑定探知未授权系统凭据详情，按可见集合做门禁过滤
    visible_rows = await secret_center.list_visible_secrets(
        db, user_id=user_id, dept_code=dept_code, only_active=False
    )
    visible_ids = {str(r.id) for r in visible_rows}

    global_items: List[Dict[str, Any]] = []
    personal_items: List[Dict[str, Any]] = []

    for b in rows:
        slot = str(b.slot or "")
        if not slot.startswith("env:"):
            continue
        var_name = slot[4:]
        if not var_name:
            continue
        is_global_row = not b.bound_by_user_id
        sec_id = str(b.secret_id or "")
        sec_obj = secrets_by_id.get(sec_id)
        # 若该系统凭据未授权给当前用户且非管理员，隐藏详情但提示「未授权」
        accessible = (sec_id in visible_ids) or (
            include_all_system and sec_obj is not None and sec_obj.owner_scope == SCOPE_SYSTEM
        )
        meta = await _describe_binding_secret(
            db,
            secret_row=sec_obj if accessible else None,
            user_id=user_id,
            dept_code=dept_code,
            include_all_system=include_all_system,
        )
        if not accessible and sec_obj is not None:
            meta["exists"] = True
            meta["status"] = "unauthorized"
            meta["name"] = "（系统默认凭据，当前账号未获授权）"
            meta["owner_scope"] = str(sec_obj.owner_scope or SCOPE_SYSTEM)

        item = {
            "id": str(b.id),
            "var_name": var_name,
            "slot": slot,
            "secret_id": sec_id if accessible else "",
            "value_path": str(b.value_path or ""),
            "is_global": is_global_row,
            "secret": meta,
            "ready": bool(
                accessible
                and meta["exists"]
                and not meta["is_inactive"]
                and meta["script_allowed"]
                and (meta["value_format"] != "json" or bool(b.value_path))
            ),
        }
        if is_global_row:
            global_items.append(item)
        else:
            personal_items.append(item)

    # 合并出对当前用户的「实际生效视图」：个人覆盖优先于平台全局默认
    effective_by_var: Dict[str, Dict[str, Any]] = {}
    for g in global_items:
        effective_by_var[g["var_name"]] = {**g, "effective_source": "global"}
    for p in personal_items:
        effective_by_var[p["var_name"]] = {
            **p,
            "effective_source": "personal",
            "overrides_global": p["var_name"] in {g["var_name"] for g in global_items},
        }

    catalog = await _load_catalog(
        db,
        user_id=user_id,
        dept_code=dept_code,
        include_all_system=include_all_system,
    )
    available_secrets = [
        {
            "id": entry.id,
            "secret_key": entry.secret_key,
            "name": entry.name,
            "owner_scope": entry.owner_scope,
            "value_format": entry.value_format,
            "value_template": entry.value_template,
            "fields": entry.fields or [],
            "script_allowed": entry.script_allowed,
            "status": entry.status,
        }
        for entry in sorted(
            catalog.values(), key=lambda e: (e.owner_scope != "user", e.secret_key)
        )
        if not entry.is_inactive
    ]

    platform_allow_script, user_allow_script = await _load_script_policy_flags(
        db, user_id=user_id
    )

    return {
        "skill_id": skill_id,
        "scope": "personal" if is_personal else "global",
        "consumer_id": cid,
        "can_edit_global": bool(can_edit_global and not is_personal),
        "global_bindings": global_items,
        "personal_bindings": personal_items,
        "effective_bindings": [
            effective_by_var[k] for k in sorted(effective_by_var.keys())
        ],
        "available_secrets": available_secrets,
        "policy": {
            "platform_allow_script": platform_allow_script,
            "user_allow_script": user_allow_script,
        },
    }


async def get_bound_env_var_status_map(
    db: AsyncSession,
    *,
    scope: str,
    skill_id: str,
    user_id: str,
    dept_code: Optional[str] = None,
    include_all_system: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """供 Skill 扫描体检调用：返回 ``{VAR_NAME: effective_binding_info}`` 映射。"""
    data = await get_skill_env_bindings(
        db,
        scope=scope,
        skill_id=skill_id,
        user_id=user_id,
        dept_code=dept_code,
        can_edit_global=False,
        include_all_system=include_all_system,
    )
    return {item["var_name"]: item for item in data.get("effective_bindings", [])}


async def save_skill_env_bindings(
    db: AsyncSession,
    *,
    scope: str,
    skill_id: str,
    items: Sequence[Dict[str, Any]],
    is_global: bool,
    user_id: str,
    actor_name: Optional[str] = None,
    dept_code: Optional[str] = None,
    can_edit_global: bool = False,
    is_system_admin: bool = False,
) -> Dict[str, Any]:
    """整表原子保存 Skill 某一层级（个人或全局默认）的环境变量绑定。"""
    is_personal = scope == "personal"
    if is_personal and is_global:
        raise SkillEnvBindingError("个人技能不支持设置全局默认绑定")
    if is_global and not (can_edit_global and is_system_admin):
        raise SkillEnvPermissionError("仅系统管理员可配置平台全局默认绑定")

    if len(items) > MAX_SKILL_ENV_BINDINGS:
        raise SkillEnvBindingError(f"单个技能最多绑定 {MAX_SKILL_ENV_BINDINGS} 个环境变量")

    cid = skill_consumer_id(scope, skill_id)
    owner_key = "" if is_global else str(user_id)

    # 先全量校验（变量名合法性、去重、目标凭据存在且有权绑定）
    normalized_items: List[Dict[str, str]] = []
    seen_vars: Set[str] = set()
    wanted_secret_ids: Set[str] = set()
    for raw in items:
        var_name = normalize_env_var_name(str(raw.get("var_name") or ""))
        if var_name in seen_vars:
            raise SkillEnvBindingError(f"环境变量「{var_name}」重复，请合并为一条")
        seen_vars.add(var_name)
        secret_id = str(raw.get("secret_id") or "").strip()
        value_path = str(raw.get("value_path") or "").strip()
        if value_path:
            if len(value_path) > 255 or value_path.startswith(".") or value_path.endswith(".") or ".." in value_path:
                raise SkillEnvBindingError(f"环境变量「{var_name}」的 JSON 字段路径「{value_path}」格式不合法")
            for seg in value_path.split("."):
                if not re.match(r"^(?:[A-Za-z0-9_-]+|\d+)$", seg):
                    raise SkillEnvBindingError(
                        f"环境变量「{var_name}」的 JSON 字段路径含非法字符：{seg}"
                    )
        if not secret_id:
            # 未选凭据视为不保存/解绑该行
            continue
        wanted_secret_ids.add(secret_id)
        normalized_items.append(
            {
                "var_name": var_name,
                "slot": f"env:{var_name}",
                "secret_id": secret_id,
                "value_path": value_path,
            }
        )

    # 校验所有目标凭据的可见性与格式规则
    secrets_map: Dict[str, UserSecret] = {}
    if wanted_secret_ids:
        visible_rows = await secret_center.list_visible_secrets(
            db, user_id=user_id, dept_code=dept_code, only_active=False
        )
        visible_by_id = {str(r.id): r for r in visible_rows}

        if is_system_admin and is_global:
            sys_rows = (
                await db.execute(
                    select(UserSecret).where(
                        UserSecret.id.in_(wanted_secret_ids),
                        UserSecret.owner_scope == SCOPE_SYSTEM,
                    )
                )
            ).scalars().all()
            for row in sys_rows:
                visible_by_id.setdefault(str(row.id), row)

        for entry in normalized_items:
            sec = visible_by_id.get(entry["secret_id"])
            if sec is None:
                raise SkillEnvPermissionError(
                    f"环境变量「{entry['var_name']}」指向的凭据不存在或无权使用"
                )
            if is_global and sec.owner_scope != SCOPE_SYSTEM:
                raise SkillEnvBindingError(
                    f"平台全局默认绑定只允许选择系统级凭据，「{sec.name}」为个人凭据"
                )
            if (sec.value_format or "text") == "json" and not entry["value_path"]:
                raise SkillEnvBindingError(
                    f"「{entry['var_name']}」绑定了结构化 JSON 凭据「{sec.name}」，必须指定要提取的字段路径"
                )
            secrets_map[str(sec.id)] = sec

    # 查出该层原有绑定做差异替换，放进单事务原子提交
    existing_rows = (
        await db.execute(
            select(SecretBinding).where(
                SecretBinding.consumer_type == CONSUMER_SKILL,
                SecretBinding.consumer_id == cid,
                SecretBinding.bound_by_user_id == owner_key,
            )
        )
    ).scalars().all()
    existing_by_slot = {str(r.slot): r for r in existing_rows}
    next_slots = {entry["slot"] for entry in normalized_items}

    # 删除已移除的槽位
    removed_slots: List[Tuple[str, Optional[str]]] = []
    for slot, row in existing_by_slot.items():
        if slot not in next_slots:
            removed_slots.append((slot, row.secret_id))
            await db.delete(row)

    # 新增或更新槽位
    upserted: List[Dict[str, str]] = []
    for entry in normalized_items:
        cur = existing_by_slot.get(entry["slot"])
        if cur is not None:
            if (
                str(cur.secret_id or "") != entry["secret_id"]
                or str(cur.value_path or "") != entry["value_path"]
            ):
                cur.secret_id = entry["secret_id"]
                cur.value_path = entry["value_path"]
                cur.strategy = "fixed"
                cur.rule_json = None
                upserted.append(entry)
        else:
            db.add(
                SecretBinding(
                    id=str(uuid.uuid4()),
                    secret_id=entry["secret_id"],
                    consumer_type=CONSUMER_SKILL,
                    consumer_id=cid,
                    slot=entry["slot"],
                    bound_by_user_id=owner_key,
                    strategy="fixed",
                    value_path=entry["value_path"],
                )
            )
            upserted.append(entry)

    await db.commit()

    # 异步独立写审计日志（失败不影响主保存）
    for slot, old_secret_id in removed_slots:
        await secret_center._audit(  # noqa: SLF001
            action="unbind",
            secret=None,
            actor_id=str(user_id),
            actor_name=actor_name,
            detail={
                "consumer_type": CONSUMER_SKILL,
                "consumer_id": cid,
                "slot": slot,
                "old_secret_id": old_secret_id,
                "global": is_global,
            },
        )
    for entry in upserted:
        await secret_center._audit(  # noqa: SLF001
            action="bind",
            secret=secrets_map.get(entry["secret_id"]),
            actor_id=str(user_id),
            actor_name=actor_name,
            detail={
                "consumer_type": CONSUMER_SKILL,
                "consumer_id": cid,
                "slot": entry["slot"],
                "value_path": entry["value_path"],
                "global": is_global,
            },
        )

    return await get_skill_env_bindings(
        db,
        scope=scope,
        skill_id=skill_id,
        user_id=user_id,
        dept_code=dept_code,
        can_edit_global=can_edit_global,
        include_all_system=is_system_admin,
    )


async def remove_skill_secret_bindings(
    db: AsyncSession,
    *,
    skill_id: str,
    scope: str,
    owner_id: Any = None,
    actor_id: Any = None,
) -> int:
    """删除 / 下架 Skill 时清理对应的 ``sys_secret_bindings`` 绑定记录并记审计。

    * ``scope="personal"``：仅清理 ``bound_by_user_id == str(owner_id)`` 的记录，绝不影响
      其他用户同名的个人技能；
    * ``scope="global"``：清理该平台技能的全局默认绑定及所有用户的个人覆盖绑定。
    * 刻意不删除 ``sys_secret_usage_logs``，保留历史取用溯源记录。
    """
    cid = skill_consumer_id(scope, skill_id)
    conds = [
        SecretBinding.consumer_type == CONSUMER_SKILL,
        SecretBinding.consumer_id == cid,
    ]
    if scope == "personal":
        if owner_id is None or str(owner_id).strip() == "":
            return 0
        conds.append(SecretBinding.bound_by_user_id == str(owner_id))

    rows = (
        await db.execute(select(SecretBinding).where(and_(*conds)))
    ).scalars().all()
    if not rows:
        return 0

    count = len(rows)
    slots = [str(r.slot) for r in rows]
    await db.execute(delete(SecretBinding).where(and_(*conds)))
    await db.commit()

    await secret_center._audit(  # noqa: SLF001
        action="unbind",
        secret=None,
        actor_id=str(actor_id) if actor_id is not None else None,
        detail={
            "consumer_type": CONSUMER_SKILL,
            "consumer_id": cid,
            "removed_count": count,
            "slots": slots[:20],
            "reason": "skill_removed",
        },
    )
    return count


async def rename_skill_secret_bindings(
    db: AsyncSession,
    *,
    old_skill_id: str,
    new_skill_id: str,
    scope: str,
    owner_id: Any = None,
) -> int:
    """重命名 Skill 时同步更新 ``sys_secret_bindings.consumer_id``。"""
    old_cid = skill_consumer_id(scope, old_skill_id)
    new_cid = skill_consumer_id(scope, new_skill_id)
    if old_cid == new_cid:
        return 0

    conds = [
        SecretBinding.consumer_type == CONSUMER_SKILL,
        SecretBinding.consumer_id == old_cid,
    ]
    if scope == "personal":
        if owner_id is None or str(owner_id).strip() == "":
            return 0
        conds.append(SecretBinding.bound_by_user_id == str(owner_id))

    result = await db.execute(
        update(SecretBinding).where(and_(*conds)).values(consumer_id=new_cid)
    )
    await db.commit()
    return int(result.rowcount or 0)
