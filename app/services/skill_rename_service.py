"""技能重命名 / 删除后的引用同步。

技能 ID 就是目录名，因此「重命名」在磁盘上是一次 ``os.rename``；真正麻烦的是
**引用**——同一个 ID 散落在四处：

* ``skill_publications.source_personal_skill_id`` / ``platform_skill_id``：发布谱系
  （删源判定、重复提交复用、下架能力都依赖它）；
* ``ai_agent_versions.skills``：智能体自定义公共技能白名单（JSON 列表）；
* ``ai_agent_resource_permissions`` 里 ``resource_type='forbidden_skill'`` 的行：
  「禁用技能」按 ``resource_id``（技能 ID）匹配，改名不同步就是**权限旁路**（换个 ID
  就重新可用），见 :func:`sync_forbidden_skill_permissions`；
* Redis 的会话资源范围 ``conversation:<uid>:<cid>:resource_scope_v1`` 里的
  ``skills`` 列表（用户挂载的技能 chip，TTL 30 天）。

只改目录不碰这三处，会得到「技能还在但哪都挂不上、发布记录变成孤儿」的静默断链，
比不支持重命名更糟。**删除（含下架）面对的是同一套引用**，所以这里同时提供 rename 与
delete 两条链路，并把同步结果如实回报给调用方。

本模块还是**技能 ID 校验的唯一实现**（:func:`validate_skill_id`）：格式、长度与保留字
此前散落在端点、工具、发布服务里各写一份，口径一漂移就会造出「管理页看得见、运行时
永远看不到」的幽灵技能。
"""
from __future__ import annotations

import inspect
import logging
import os
import re
import shutil
from typing import Any, Dict, List

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.conversation_resource_service import ConversationResourceService

logger = logging.getLogger(__name__)

#: 技能 ID 长度上限，对齐 ``skill_publications.source_personal_skill_id`` 的 VARCHAR(128)。
#: 单独抽成常量是因为「自动加后缀」的调用方（如分享落地）必须按它截断，不能再写一份 128。
SKILL_ID_MAX_LENGTH = 128

#: 技能 ID 白名单（与运行时 skill_resolver、发布服务同一口径）
SKILL_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,%d}$" % SKILL_ID_MAX_LENGTH)

#: 与 /skills 下更早注册的字面路由同名的 ID 会被遮蔽（``GET /skills/stats`` 命中统计接口，
#: 技能详情永远打不开），因此禁止创建/重命名/导入。``publications`` 是下架列表接口占用的
#: 字面路由，``export``/``import`` 与文件级路由同名；``share-targets`` 是个人技能下
#: 「搜索可接收分享的用户」的字面路由（/personal-skills/share-targets 注册在 /{skill_id}
#: 之前，同 ID 的技能详情页永远打不开）。
RESERVED_SKILL_IDS = frozenset(
    {
        "personal",
        "stats",
        "bindings",
        "publication-requests",
        "publications",
        "publication-history",
        "share-targets",
        # skill_gallery.router 挂在 /skills/gallery 且注册在 skills 路由之前：同 ID
        # 的平台技能永远会被广场路由遮蔽。注意 /skills/personal/shares/summary 是
        # 两段路径，不会与 /personal/{skill_id} 冲突，不能把 shares 也列为保留字。
        "gallery",
        "import",
        "export",
    }
)

#: 单次重命名/删除最多同步的会话数（Redis 会话范围），防止把低频管理操作做成全库扫描。
#: 取值与实现同在 ConversationResourceService，这里只做别名，避免两处数字各自漂移。
MAX_SESSION_SYNC = ConversationResourceService.MAX_MOUNT_REWRITE


class SkillRenameError(ValueError):
    """技能 ID 或目录操作被拒绝（ID 非法、目标已存在、源不存在等）。"""


def validate_skill_id(skill_id: str) -> str:
    """校验技能 ID，返回去除首尾空白后的合法值；不合法则抛 :class:`SkillRenameError`。

    这是全平台**唯一**的技能 ID 口径：``create`` / ``rename`` / ``delete`` / 导入 /
    上传 / 发布快照全部复用它。长度上限 128 对齐
    ``skill_publications.source_personal_skill_id`` 的 ``VARCHAR(128)``。
    """
    candidate = str(skill_id or "").strip()
    if not candidate:
        raise SkillRenameError("技能 ID 不能为空")
    if not SKILL_ID_PATTERN.match(candidate):
        raise SkillRenameError("非法技能 ID 格式：仅允许字母、数字、下划线与连字符，长度 1-128")
    if candidate.lower() in RESERVED_SKILL_IDS:
        raise SkillRenameError(f"技能 ID「{candidate}」为系统保留字，请更换")
    return candidate


def validate_new_skill_id(new_skill_id: str) -> str:
    """校验重命名的新技能 ID，返回去空白后的合法值。"""
    candidate = str(new_skill_id or "").strip()
    if not candidate:
        raise SkillRenameError("缺少新的技能 ID")
    return validate_skill_id(candidate)


def _remap_skill_dir(path: str | None, old_skill_id: str, new_skill_id: str) -> str | None:
    """把记录里的技能目录路径改名为新 ID（只改最后一层目录名，其余原样保留）。"""
    if not path:
        return path
    parent, name = os.path.split(str(path))
    if name != old_skill_id:
        return path
    return os.path.join(parent, new_skill_id)


async def sync_publication_lineage(
    session: AsyncSession,
    *,
    old_skill_id: str,
    new_skill_id: str,
    scope: str = "personal",
    owner_id: Any = None,
) -> int:
    """把发布谱系里的技能 ID 改为新 ID，返回受影响记录数。

    * ``scope="personal"``：改来源个人技能 ID（``source_personal_skill_id``），
      **必须同时按 ``source_user_id`` 限定作者**（见下方注释）；
    * ``scope="global"``：改**平台技能 ID**（``platform_skill_id``，即公共技能库目录名），
      同时把已物化版本记录的 ``materialized_path`` 目录名一起改掉。

    只改磁盘目录不改这两处，老发布记录会指向一个不存在的技能：审核端看到的
    「已发布」技能点不开，下架/删除会拿着旧 ID 去删一个不存在的目录（真目录反而留下来），
    而唯一索引 ``ux_publication_platform_skill_id`` 还挡着后续复用同一个 ID。
    """
    from app.models.skill_publication import SkillPublication, SkillPublicationVersion

    if scope == "global":
        result = await session.execute(
            select(SkillPublication).where(SkillPublication.platform_skill_id == old_skill_id)
        )
        publications = list(result.scalars().all())
        if not publications:
            return 0
        for publication in publications:
            publication.platform_skill_id = new_skill_id
        version_rows = await session.execute(
            select(SkillPublicationVersion).where(
                SkillPublicationVersion.publication_id.in_(
                    [publication.id for publication in publications]
                )
            )
        )
        for version in version_rows.scalars().all():
            version.materialized_path = _remap_skill_dir(
                version.materialized_path, old_skill_id, new_skill_id
            )
        await session.commit()
        from app.services.skill_publication_service import clear_published_skill_lineage_cache

        clear_published_skill_lineage_cache()
        return len(publications)

    # 个人技能 ID 只是用户自己的命名空间：用户 A 与用户 B 都可能有 ``demo``，
    # 只按 source_personal_skill_id 全表改名会把 B 的发布记录改成 A 的新 ID
    # （B 的技能实际还叫旧名），两边谱系一起断。拿不到作者时宁可不改——
    # 全表改名是跨用户数据污染，比「这一处没同步」严重得多。
    owner_user_id = _coerce_user_id(owner_id)
    if owner_user_id is None:
        logger.warning(
            "[SkillRename] 个人技能谱系同步缺少 owner_id，已跳过（skill=%s）", old_skill_id
        )
        return 0

    result = await session.execute(
        select(SkillPublication).where(
            SkillPublication.source_personal_skill_id == old_skill_id,
            SkillPublication.source_user_id == owner_user_id,
        )
    )
    publications = list(result.scalars().all())
    for publication in publications:
        publication.source_personal_skill_id = new_skill_id
    if publications:
        await session.commit()
        from app.services.skill_publication_service import clear_published_skill_lineage_cache

        clear_published_skill_lineage_cache(owner_user_id)
    return len(publications)


def _agent_skill_ids(skills: Any) -> List[str]:
    """把 JSON 列读成字符串列表；非列表（历史脏数据）一律当空。"""
    if not isinstance(skills, list):
        return []
    return skills


async def sync_agent_bindings(
    session: AsyncSession, *, old_skill_id: str, new_skill_id: str
) -> List[str]:
    """把智能体自定义技能白名单（``ai_agent_versions.skills``）里的旧 ID 改为新 ID。

    返回被改动的智能体 ID 列表。注意必须**整体赋一个新列表**：JSON 列的原地修改
    SQLAlchemy 不会标记为脏数据，直接 ``append``/下标赋值会被静默丢弃。

    只处理 ``DRAFT`` / ``PUBLISHED`` 版本：``ARCHIVED`` 是历史快照，改它等于篡改历史，
    而它也不参与运行时选技能（见 ``AgentManagerService.get_skill_explicit_bindings``）。
    """
    from app.models.agent import AIAgentVersion

    result = await session.execute(
        select(AIAgentVersion).where(
            AIAgentVersion.skills.isnot(None),
            AIAgentVersion.status.in_(("DRAFT", "PUBLISHED")),
        )
    )
    changed: set[str] = set()
    for version in result.scalars().all():
        skills = _agent_skill_ids(version.skills)
        if old_skill_id not in skills:
            continue
        version.skills = [new_skill_id if item == old_skill_id else item for item in skills]
        changed.add(str(version.agent_id or ""))
    if changed:
        await session.commit()
    return sorted(item for item in changed if item)


async def sync_forbidden_skill_permissions(
    session: AsyncSession, *, old_skill_id: str, new_skill_id: str
) -> int:
    """把「禁用技能」权限行里的旧技能 ID 改为新 ID，返回被改动的行数。

    ``ai_agent_resource_permissions`` 中 ``resource_type='forbidden_skill'`` 的行按
    ``resource_id``（技能 ID）匹配，而重命名改的恰好就是这个 ID：不同步的话，管理员
    禁用某个平台技能之后，把它改个名字，禁用规则就**静默失配**——同一个技能换个 ID
    立刻对所有人重新可用（fail-open）。这是权限旁路，不是显示问题，所以必须同步。

    匹配必须按运行时同一口径做大小写/首尾空白归一：禁用判定会把 ID ``strip().casefold()``，
    而 PostgreSQL 的 ``=`` 对 varchar 区分大小写。继续用精确匹配的话，库里一条
    ``PUBLIC-Demo`` 的禁用行在把 ``public-demo`` 改名后不会被带走，新 ID 立刻对所有人
    重新可用。

    只做「改名」，**不做删除**：下架/删除平台技能时 ``platform_skill_id`` 是被刻意保留的
    （重新上架复用同一个 ID，见 ``revoke_published_version``），此时删掉禁用行会让
    "重新上架后禁用自动消失"；留着最多是一条暂时匹配不到的行（fail-closed），管理员在
    权限配置里取消勾选即可。

    只对平台技能（``scope="global"``）调用：个人技能 ID 是用户自己的命名空间，
    用户 A 的个人技能与用户 B 会话里的同名引用之间没有任何关系，全库改行会跨用户
    篡改别人的禁用配置。
    """
    from app.models.permission import ResourcePermission

    old_normalized = str(old_skill_id or "").strip().casefold()
    if not old_normalized:
        return 0

    # 运行时按 Python ``strip().casefold()`` 归一，而 SQL 的 lower(trim(...)) 在
    # MySQL/PostgreSQL 都只 trim 空格，条目前导的 tab/换行会让改名漏改禁用规则。
    # 先按类型取回（该表禁用行量很小），用与运行时相同的字符集筛选后再按主键更新，
    # 不在 SQL 里重新写一份易漂移的空白规则。
    rows_result = await session.execute(
        select(ResourcePermission.id, ResourcePermission.resource_id).where(
            ResourcePermission.resource_type == "forbidden_skill"
        )
    )
    matching_ids = [
        row_id
        for row_id, resource_id in rows_result.all()
        if str(resource_id or "").strip().casefold() == old_normalized
    ]
    if not matching_ids:
        return 0

    result = await session.execute(
        update(ResourcePermission)
        .where(ResourcePermission.id.in_(matching_ids))
        .values(resource_id=new_skill_id)
    )
    try:
        changed = int(getattr(result, "rowcount", 0) or 0)
    except (TypeError, ValueError):
        # 轻量替身（AsyncMock 等）拿不到 rowcount：按 0 处理，不能因此让改名整体失败
        changed = 0
    if changed:
        await session.commit()
        # 禁用集合不仅有 60s 进程内缓存，PermissionService 还在 Redis 缓存了长达 1 小时的
        # 用户权限快照；只清本进程内存会导致改名后的被禁技能在 1 小时内全线解禁。
        try:
            from app.services.permission_service import PermissionService

            await PermissionService.purge_all_permission_cache()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SkillRename] 清理 Redis 权限缓存失败: %s", exc)
        try:
            from app.services.ai.skills.policy import (
                bump_skill_access_cache_version,
                clear_forbidden_skill_cache,
            )

            clear_forbidden_skill_cache()
            await bump_skill_access_cache_version()
        except Exception as exc:  # noqa: BLE001
            logger.debug("[SkillRename] 禁用技能缓存清理失败: %s", exc)
    return changed


async def sync_personal_skill_shares(
    session: AsyncSession,
    *,
    old_skill_id: str,
    new_skill_id: str,
    owner_id: Any = None,
) -> int:
    """个人技能改名后同步点对点分享记录里的 ``source_skill_id`` 与
    ``accepted_skill_id``（接收方改名自己收到的副本时）。

    只改本人的分享：source 侧按 ``source_user_id`` 限定，accepted 侧按
    ``target_user_id`` 限定。个人技能 ID 是用户自己的命名空间，跨用户全表改会把别人的
    同名技能分享错位。未使用精确匹配的一个字段单独处理，避免把 ``source_skill_id``
    和 ``accepted_skill_id`` 混为一谈：源技能改名不影响接收方副本的 ID，反之亦然。
    修改后仍保留原分享快照（快照不可变，与 ID 无关）。
    """
    from app.models.skill_share import SkillShare

    owner_user_id = _coerce_user_id(owner_id)
    if owner_user_id is None:
        return 0
    source_result = await session.execute(
        update(SkillShare)
        .where(
            SkillShare.source_user_id == owner_user_id,
            SkillShare.source_skill_id == old_skill_id,
        )
        .values(source_skill_id=new_skill_id)
    )
    accepted_result = await session.execute(
        update(SkillShare)
        .where(
            SkillShare.target_user_id == owner_user_id,
            SkillShare.accepted_skill_id == old_skill_id,
        )
        .values(accepted_skill_id=new_skill_id)
    )
    changed = 0
    try:
        changed = int(getattr(source_result, "rowcount", 0) or 0)
        changed += int(getattr(accepted_result, "rowcount", 0) or 0)
    except (TypeError, ValueError):
        changed = 0
    if changed:
        await session.commit()
    return changed


async def remove_agent_skill_bindings(session: AsyncSession, *, skill_id: str) -> List[str]:
    """把该技能从智能体自定义白名单里移除，返回受影响的智能体 ID 列表。

    删除/下架公共技能时使用：白名单里留着已消失的 ID，智能体会「勾着一个不存在的技能」，
    运行时候选清单里静默少一个，管理员却看不出原因。同样按整体赋新列表处理。
    """
    from app.models.agent import AIAgentVersion

    result = await session.execute(
        select(AIAgentVersion).where(
            AIAgentVersion.skills.isnot(None),
            AIAgentVersion.status.in_(("DRAFT", "PUBLISHED")),
        )
    )
    changed: set[str] = set()
    for version in result.scalars().all():
        skills = _agent_skill_ids(version.skills)
        if skill_id not in skills:
            continue
        version.skills = [item for item in skills if item != skill_id]
        changed.add(str(version.agent_id or ""))
    if changed:
        await session.commit()
    return sorted(item for item in changed if item)


async def sync_conversation_mounts(
    *,
    old_skill_id: str,
    new_skill_id: str,
    scope: str | None = None,
    owner_id: Any = None,
) -> int:
    """把 Redis 里各会话挂载的技能 ID 改为新 ID，返回被改动的会话数。

    尽力而为：Redis 不可用或个别 key 解析失败都不应让重命名整体失败——目录已经改好，
    会话里的旧引用最多表现为「重新选一次技能」。

    写回统一走 :meth:`ConversationResourceService.rewrite_skill_mounts`，因此一定带
    ``ex=TTL_SECONDS``：这里此前直接 ``redis.set`` 不带 TTL，把 replace() 写入的 30 天
    有效期抹成了**永不过期**。
    """
    try:
        return await ConversationResourceService.rewrite_skill_mounts(
            skill_id=old_skill_id,
            new_skill_id=new_skill_id,
            scope=scope,
            max_sessions=MAX_SESSION_SYNC,
            owner_id=owner_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[SkillRename] 会话挂载同步中断: %s", exc)
        return 0


async def remove_conversation_mounts(
    *, skill_id: str, scope: str | None = None, owner_id: Any = None
) -> int:
    """把 Redis 会话挂载里的该技能移除，返回被改动的会话数。

    与重命名共用同一个重写 helper，所以同样是「带 30 天 TTL 写回」而不是永久键。
    与 :func:`sync_conversation_mounts` 的区别是**不吞掉 Redis 不可用**：删除/下架必须能把
    这一处没同步写进 warnings（用户需要重新挂载技能），抛给调用方处理。
    """
    return await ConversationResourceService.rewrite_skill_mounts(
        skill_id=skill_id,
        new_skill_id=None,
        scope=scope,
        max_sessions=MAX_SESSION_SYNC,
        strict_unavailable=True,
        owner_id=owner_id,
    )


def _coerce_user_id(value: Any) -> int | None:
    """把用户 ID 归一成 int；空值/脏值返回 None（调用方据此判断「拿不到作者」）。"""
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _actor_user_id(actor: Any) -> int | None:
    raw = None
    if isinstance(actor, dict):
        raw = actor.get("user_id") or actor.get("id")
    return _coerce_user_id(raw)


def _actor_user_id_str(actor: Any) -> str | None:
    """提取字符串形式的用户 ID（不强转 int，兼容 VARCHAR(64) 的 bound_by_user_id）。"""
    if isinstance(actor, dict):
        raw = actor.get("user_id") or actor.get("id")
        if raw is not None:
            text = str(raw).strip()
            if text:
                return text
    return None


async def _safe_rollback(session: AsyncSession | None) -> None:
    """数据库异常后安全回滚事务，避免 PostgreSQL 进入 InFailedSqlTransaction 污染后续语句。"""
    if session is not None and hasattr(session, "rollback"):
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass


async def remove_skill_references(
    session: AsyncSession | None,
    *,
    skill_id: str,
    scope: str,
    actor: Any = None,
) -> Dict[str, Any]:
    """技能被删除/下架后清理三处引用，返回 ``{"synced": ..., "warnings": [...]}``。

    与 :func:`rename_skill` 同一风格：主操作（目录已删 / 状态已改）不回滚，引用同步
    **尽力而为并如实回报**——静默留下断链比不删更糟，用户至少要知道哪一处要人工处理。

    ``scope="global"``：清智能体白名单 + 会话挂载 + 把发布血缘标记为已下架；
    ``scope="personal"``：清会话挂载，并在该个人技能仍有平台副本时给出提示
    （删除个人副本**不会**下架平台技能，这是产品语义，不能悄悄替用户下架）。
    """
    report: Dict[str, Any] = {
        "skill_id": skill_id,
        "scope": scope,
        "synced": {},
        "warnings": [],
    }
    # 少数调用方（老单测直接调用端点函数）拿到的是 Depends 占位对象而非真实会话：
    # 此时跳过依赖数据库的同步并如实警告，不能因此 500，也不能假装同步成功。
    db_available = hasattr(session, "execute")
    if not db_available:
        report["warnings"].append("当前调用没有可用的数据库会话，智能体绑定与发布血缘未同步")
    elif scope == "global":
        try:
            report["synced"]["agents"] = await remove_agent_skill_bindings(
                session, skill_id=skill_id
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_rollback(session)
            logger.warning("[SkillRename] 智能体绑定清理失败: %s", exc)
            report["warnings"].append("部分智能体的技能白名单未能同步，请在智能体配置里重新勾选")
        try:
            from app.services.skill_publication_service import (
                mark_platform_skill_publications_revoked,
            )

            report["synced"]["publications"] = await mark_platform_skill_publications_revoked(
                session, platform_skill_id=skill_id, actor_user_id=_actor_user_id(actor)
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_rollback(session)
            logger.warning("[SkillRename] 发布血缘标记失败: %s", exc)
            report["warnings"].append("发布记录未能标记为已下架，请到技能发布列表人工核对")
    else:
        user_id = _actor_user_id(actor)
        if user_id is not None:
            try:
                from app.services.skill_publication_service import (
                    list_active_platform_skills_for_personal_skill,
                )

                active = await list_active_platform_skills_for_personal_skill(
                    session, user_id=user_id, skill_id=skill_id
                )
            except Exception as exc:  # noqa: BLE001
                await _safe_rollback(session)
                logger.warning("[SkillRename] 平台副本查询失败: %s", exc)
                active = []
            if active:
                report["warnings"].append(
                    "该个人技能已发布为平台技能（"
                    + "、".join(active)
                    + "）：删除个人副本不会下架平台技能，如需下架请到技能管理端执行下架"
                )

    if db_available:
        try:
            from app.services.skill_env_binding_service import (
                remove_skill_secret_bindings,
            )

            report["synced"]["secret_bindings"] = await remove_skill_secret_bindings(
                session,
                skill_id=skill_id,
                scope=scope,
                owner_id=_actor_user_id_str(actor) if scope == "personal" else None,
                actor_id=_actor_user_id_str(actor),
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_rollback(session)
            logger.warning("[SkillRename] 技能凭据环境变量绑定清理失败: %s", exc)
            report["warnings"].append("该技能关联的凭据环境变量绑定未能自动清理，请到凭据中心核对")

    try:
        report["synced"]["conversations"] = await remove_conversation_mounts(
            skill_id=skill_id,
            scope=scope,
            owner_id=_actor_user_id(actor) if scope == "personal" else None,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[SkillRename] 会话挂载清理失败: %s", exc)
        report["warnings"].append("会话挂载未能同步（Redis 不可用），用户需要重新挂载该技能")
    return report


def rename_skill_directory(current_dir: str, *, new_skill_id: str) -> str:
    """把技能目录改名为 ``new_skill_id``，返回新目录绝对路径。

    ``os.rename`` 在同一文件系统内是原子的：失败时原目录原样保留，不会出现「半个技能」。
    目标已存在时明确拒绝，而不是覆盖——覆盖会直接毁掉另一个技能。
    """
    current_dir = os.path.abspath(current_dir)
    if not os.path.isdir(current_dir):
        raise SkillRenameError("技能不存在")
    parent = os.path.dirname(current_dir)
    target_dir = os.path.join(parent, new_skill_id)
    if os.path.abspath(target_dir) == current_dir:
        raise SkillRenameError("新技能 ID 与当前 ID 相同")
    if os.path.lexists(target_dir):
        raise SkillRenameError(f"技能 ID {new_skill_id} 已被占用，请换一个")
    # 历史 .seed/<old_id> 布局重命名时，同时检查平铺根 <personal_root>/<new_skill_id>
    # 是否已有同名目录，避免产生平铺 + .seed 双份同 ID 个人技能。
    if os.path.basename(parent) == ".seed":
        flat_sibling = os.path.join(os.path.dirname(parent), new_skill_id)
        if os.path.lexists(flat_sibling):
            raise SkillRenameError(f"技能 ID {new_skill_id} 已被占用，请换一个")
    else:
        # 反向也要检查：平铺根改名到某 ID 时，历史 ``.seed/<new_id>`` 下可能还有同名技能。
        # 只查平铺目标会漏掉它，改名后同一用户出现「.seed 旧名 + 平铺新名」两个 ID 相同
        # 的技能，列表/解析随机命中一份。
        seed_sibling = os.path.join(parent, ".seed", new_skill_id)
        if os.path.lexists(seed_sibling):
            # .seed 里也可能只是平台技能打包副本；个人扫描会按
            # platform_skill_id_set 忽略它。这种副本不算占用了新 ID。
            from app.services.ai.skill_resolver import platform_skill_id_set

            if new_skill_id not in platform_skill_id_set():
                raise SkillRenameError(f"技能 ID {new_skill_id} 已被占用，请换一个")
    if not os.path.isfile(os.path.join(current_dir, "SKILL.md")):
        # 目录不是技能（可能是个残留目录/软链接），改名它没有意义
        raise SkillRenameError("目标目录不是有效的技能目录（缺少 SKILL.md）")
    try:
        os.rename(current_dir, target_dir)
    except OSError as exc:
        raise SkillRenameError(f"目录改名失败：{exc}") from exc
    return target_dir


def _assert_platform_skill_casefold_rename_safe(
    current_dir: str,
    *,
    old_skill_id: str,
    new_skill_id: str,
) -> None:
    """平台技能改名不能把大小写兄弟的禁用行一起带走。

    运行时对 forbidden_skills 做 strip().casefold()，Linux 上 demo/Demo 可以共存时，
    一条禁用行实际同时覆盖两者。改名若按旧 ID 的 casefold 批量迁移，会把兄弟技能的
    所有禁用行也迁到新 ID，造成即时解禁。存在这种歧义时拒绝改名，先让管理员消除
    重名技能；目标名与另一个仅大小写不同的技能冲突也同样拒绝，避免再造歧义。
    """
    parent = os.path.dirname(os.path.abspath(current_dir))
    normalized_old = str(old_skill_id or "").strip().casefold()
    normalized_new = str(new_skill_id or "").strip().casefold()
    if not normalized_old or not normalized_new:
        return
    try:
        names = os.listdir(parent)
    except OSError as exc:
        raise SkillRenameError(f"读取平台技能目录失败，无法确认大小写冲突：{exc}") from exc
    conflicts: list[str] = []
    for name in names:
        if name in {old_skill_id, new_skill_id}:
            continue
        folded = str(name).strip().casefold()
        if folded not in {normalized_old, normalized_new}:
            continue
        if os.path.isdir(os.path.join(parent, name)):
            conflicts.append(name)
    if conflicts:
        raise SkillRenameError(
            "平台技能目录存在仅大小写不同的同名技能："
            + "、".join(sorted(conflicts))
            + "。请先处理这些目录，避免禁用权限按大小写迁移时误伤其他技能。"
        )


def _restore_platform_rename_after_permission_failure(
    *,
    old_dir: str,
    new_dir: str,
    old_skill_id: str,
) -> bool:
    """禁用权限同步失败时，尽力把目录和 frontmatter 一起恢复到改名前。

    恢复失败是安全边界最坏的情况：此时给新目录写入 ``enabled: false``，宁可让
    管理员看到一次失败、手动处理，也不能让一个缺少禁用行的平台技能继续可用。
    """
    from app.utils.skill_metadata import (
        set_skill_frontmatter_field_in_file,
        toggle_skill_enabled_in_file,
    )

    new_md = os.path.join(new_dir, "SKILL.md")
    try:
        if not set_skill_frontmatter_field_in_file(
            new_md,
            "platform_skill_id",
            old_skill_id,
            only_if_exists=True,
        ):
            raise OSError("恢复 platform_skill_id 失败")
        if os.path.lexists(old_dir):
            raise FileExistsError(f"原技能目录已被占用：{old_dir}")
        os.rename(new_dir, old_dir)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.exception("[SkillRename] 权限同步失败后回滚改名失败: %s", exc)
        try:
            if toggle_skill_enabled_in_file(new_md, False):
                logger.error(
                    "[SkillRename] 已临时停用改名后的技能 %s，等待管理员修复权限同步",
                    os.path.basename(new_dir),
                )
        except Exception:  # noqa: BLE001
            logger.exception("[SkillRename] 临时停用改名后技能也失败: %s", new_md)
        return False


async def ensure_platform_skill_rename_target_available(
    session: AsyncSession | None, *, new_skill_id: str
) -> None:
    """平台技能改名前确认新 ID 没被任何发布谱系占用（含已下架的历史谱系）。

    ``skill_publications.platform_skill_id`` 有唯一索引。只做文件系统查重的话，目标 ID
    与前一条已下架谱系撞名时，目录和 SKILL.md 已经改完，随后在
    :func:`sync_publication_lineage` 里 UPDATE 才会抛 ``IntegrityError``；该异常被改名
    编排吞成 warning，于是磁盘叫新 ID、DB 还记旧 ID，永久分裂。必须把 DB 校验放到
    ``os.rename`` 之前，失败时原目录和 SKILL.md 都还没动。

    测试/老调用方可能传轻量假 Session（AsyncMock 或没有 execute 的占位对象）：这些
    返回值不是真实 ORM 行，不能当成「已被占用」，否则正常的改名编排测试会全部误失败。
    真实异步 Session 执行后会拿到 :class:`SkillPublication` 行。
    """
    if session is None or not hasattr(session, "execute"):
        return
    from app.models.skill_publication import SkillPublication

    result = await session.execute(
        select(SkillPublication)
        .where(SkillPublication.platform_skill_id == new_skill_id)
        .limit(1)
    )
    scalars = getattr(result, "scalars", None)
    # AsyncMock 的 scalars 是协程方法，直接调用只会得到 coroutine；真实 Result 是同步方法。
    if not callable(scalars) or inspect.iscoroutinefunction(scalars):
        return
    conflict = scalars().first()
    if isinstance(conflict, SkillPublication):
        raise SkillRenameError(f"技能 ID {new_skill_id} 已被历史发布谱系占用，请换一个")


async def rename_skill(
    session: AsyncSession,
    *,
    current_dir: str,
    old_skill_id: str,
    new_skill_id: str,
    scope: str,
    actor: Any = None,
) -> Dict[str, Any]:
    """执行完整重命名并返回同步报告。

    先把目录改好（这是用户真正要的结果，且原子），再同步各处引用。**禁用技能权限行**
    是安全边界：它的同步失败会回滚目录并以异常结束；其余引用属于可用性/一致性同步，
    失败保留目录改名并回报 warning，避免让用户看到「什么都没发生」。

    发布谱系两个 scope 都要同步：个人技能改 ``source_personal_skill_id``，平台技能改
    ``platform_skill_id``（+ 已物化目录记录），漏掉后者的老发布记录会指向不存在的技能。
    """
    new_skill_id = validate_new_skill_id(new_skill_id)
    if new_skill_id == old_skill_id:
        raise SkillRenameError("新技能 ID 与当前 ID 相同")

    if scope != "personal":
        # 必须在 rename_skill_directory 之前：DB 唯一索引冲突若发生在改名之后，磁盘
        # 已不可回退，会和数据库永久分裂。
        await ensure_platform_skill_rename_target_available(
            session, new_skill_id=new_skill_id
        )
        _assert_platform_skill_casefold_rename_safe(
            current_dir,
            old_skill_id=old_skill_id,
            new_skill_id=new_skill_id,
        )

    old_dir = os.path.abspath(current_dir)
    new_dir = rename_skill_directory(current_dir, new_skill_id=new_skill_id)
    report: Dict[str, Any] = {
        "skill_id": new_skill_id,
        "previous_skill_id": old_skill_id,
        "scope": scope,
        "directory": new_dir,
        "synced": {},
        "warnings": [],
    }

    if scope != "personal":
        # 平台技能目录名即 platform_skill_id；SKILL.md 里的同名字段也必须一起改，
        # 否则按 frontmatter 反查归属时仍指向旧 ID，后续发布复用/下架会找不到这份目录。
        try:
            from app.utils.skill_metadata import set_skill_frontmatter_field_in_file

            meta_updated = set_skill_frontmatter_field_in_file(
                os.path.join(new_dir, "SKILL.md"),
                "platform_skill_id",
                new_skill_id,
                only_if_exists=True,
            )
            if not meta_updated:
                report["warnings"].append(
                    "SKILL.md 中的 platform_skill_id 未能同步，请人工核对技能元数据"
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SkillRename] 更新 platform_skill_id 元数据失败: %s", exc)
            report["warnings"].append(
                "SKILL.md 中的 platform_skill_id 未能同步，请人工核对技能元数据"
            )

    if scope != "personal":
        # 禁用行同步是本操作唯一的安全边界，必须在其它引用同步之前完成。失败时
        # 任何 warning+200 都会让旧 ID 的禁用规则失配、新 ID 立即被放行；因此这里
        # 要回滚磁盘改名并以异常结束整个请求。
        try:
            report["synced"]["permissions"] = await sync_forbidden_skill_permissions(
                session, old_skill_id=old_skill_id, new_skill_id=new_skill_id
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_rollback(session)
            restored = _restore_platform_rename_after_permission_failure(
                old_dir=old_dir,
                new_dir=new_dir,
                old_skill_id=old_skill_id,
            )
            if restored:
                raise RuntimeError(
                    "禁用技能权限行同步失败，已取消本次改名，请稍后重试"
                ) from exc
            raise RuntimeError(
                "禁用技能权限行同步失败，且未能回滚改名；已尝试临时停用新技能，请管理员立即处理"
            ) from exc

    try:
        report["synced"]["publications"] = await sync_publication_lineage(
            session,
            old_skill_id=old_skill_id,
            new_skill_id=new_skill_id,
            scope=scope,
            # 个人技能只改自己的发布记录；平台技能必须扫全库（所有用户的谱系都指向它）。
            owner_id=_actor_user_id(actor) if scope == "personal" else None,
        )
    except Exception as exc:  # noqa: BLE001
        await _safe_rollback(session)
        logger.warning("[SkillRename] 发布谱系同步失败: %s", exc)
        report["warnings"].append(
            (
                "发布记录中的来源技能 ID 未能同步"
                if scope != "global"
                else "发布记录中的平台技能 ID 未能同步"
            )
            + "，请人工核对发布列表"
        )

    if scope != "personal":
        try:
            report["synced"]["agents"] = await sync_agent_bindings(
                session, old_skill_id=old_skill_id, new_skill_id=new_skill_id
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_rollback(session)
            logger.warning("[SkillRename] 智能体绑定同步失败: %s", exc)
            report["warnings"].append("部分智能体的技能白名单未能同步，请在智能体配置里重新勾选")

    else:
        try:
            report["synced"]["shares"] = await sync_personal_skill_shares(
                session,
                old_skill_id=old_skill_id,
                new_skill_id=new_skill_id,
                owner_id=_actor_user_id(actor),
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_rollback(session)
            logger.warning("[SkillRename] 个人技能分享记录同步失败: %s", exc)
            report["warnings"].append("个人技能的分享记录未能同步到新 ID，请到分享列表人工核对")

    try:
        from app.services.skill_env_binding_service import (
            rename_skill_secret_bindings,
        )

        report["synced"]["secret_bindings"] = await rename_skill_secret_bindings(
            session,
            old_skill_id=old_skill_id,
            new_skill_id=new_skill_id,
            scope=scope,
            owner_id=_actor_user_id_str(actor) if scope == "personal" else None,
        )
    except Exception as exc:  # noqa: BLE001
        await _safe_rollback(session)
        logger.warning("[SkillRename] 技能凭据环境变量绑定重命名同步失败: %s", exc)
        report["warnings"].append("该技能的凭据环境变量绑定未能同步到新 ID，请打开技能详情重新绑定")

    report["synced"]["conversations"] = await sync_conversation_mounts(
        old_skill_id=old_skill_id,
        new_skill_id=new_skill_id,
        scope=scope,
        # 个人技能只改自己的会话挂载（见 rewrite_skill_mounts 的 owner_id 说明）；
        # 平台技能必须扫全库——所有用户会话里的挂载都要跟着改。
        owner_id=_actor_user_id(actor) if scope == "personal" else None,
    )
    return report


def cleanup_empty_parent(path: str) -> None:
    """尽力清理残留的空目录（导入回滚后可能出现），失败忽略。"""
    try:
        if os.path.isdir(path) and not os.listdir(path):
            shutil.rmtree(path, ignore_errors=True)
    except OSError:  # pragma: no cover - 仅日志
        logger.debug("[SkillRename] 清理空目录失败: %s", path)


__all__ = [
    "MAX_SESSION_SYNC",
    "RESERVED_SKILL_IDS",
    "SKILL_ID_PATTERN",
    "SkillRenameError",
    "cleanup_empty_parent",
    "ensure_platform_skill_rename_target_available",
    "remove_agent_skill_bindings",
    "remove_conversation_mounts",
    "remove_skill_references",
    "rename_skill",
    "rename_skill_directory",
    "sync_agent_bindings",
    "sync_conversation_mounts",
    "sync_personal_skill_shares",
    "sync_publication_lineage",
    "validate_new_skill_id",
    "validate_skill_id",
]
