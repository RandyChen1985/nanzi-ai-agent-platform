"""凭据解析：把「谁、在什么场景、给哪个槽位要值」变成一次受控的取值。

这是整个凭据中心唯一的取值路径。所有闸门都在这里收口：

1. **绑定**：``(consumer_type, consumer_id, slot)`` 必须已声明，且绑定者要么是
   管理员（``bound_by_user_id IS NULL``）要么就是本次执行主体；
2. **授权**：系统级凭据必须 grant 给该用户（直接授权或命中部门）；
3. **判定**：交给 ``policy.evaluate_secret``（状态 / 有效期 / 场景 / 域名）；
4. **解密**：只有前三步都通过才解密，结果包在 ``SensitiveValue`` 里；
5. **留痕**：无论成功还是被拒都写一条流水，删除凭据不删记录。

**fail-closed**：查表失败（迁移没执行、库抖动）一律按「没有这条凭据」处理，
调用方退回自己的默认逻辑。绝不因为「查不到」就放行——那等于把白名单变成摆设。
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import and_, or_, select

from app.core.orm import AsyncSessionLocal
from app.models.secret import SecretBinding, SecretGrant, SecretUsageLog, SecretUserPref, UserSecret
from app.services.secrets.references import stringify_field_value

#: 入参名里出现这些片段就当作敏感值，不进错误信息
_SENSITIVE_ARG_HINTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "private",
)


def _is_sensitive_arg(name: str) -> bool:
    """这个入参名是不是「值不该外露」的那类（密码、token …）。"""
    lowered = (name or "").lower()
    return any(hint in lowered for hint in _SENSITIVE_ARG_HINTS)


def _preview_arg(name: str, raw: Any) -> str:
    """把入参值渲染成错误信息里能看的样子。

    「值为什么没匹配上」必须能看见值本身，否则用户只能靠猜。但这个值可能来自
    任意入参名（password / token / api_key …），而错误信息会进会话正文、日志和
    前端弹窗——所以敏感名一律打码，过长截断，避免把凭据明文顺手写出去。
    """
    text = stringify_field_value(raw)
    if _is_sensitive_arg(name):
        return "***"
    return text if len(text) <= 64 else text[:61] + "…"
from app.services.secrets.policy import (
    CONSUMER_SCRIPT,
    CONSUMER_SKILL,
    SCENE_SANDBOX_SCRIPT,
    SCRIPT_SCENES,
    DENY_BINDING,
    DENY_GRANT,
    DENY_NOT_FOUND,
    DENY_RULE_MISS,
    GRANTEE_ALL,
    GRANTEE_DEPT,
    GRANTEE_USER,
    SecretContext,
    SecretRecord,
    SensitiveValue,
    evaluate_secret,
    normalize_host,
)

logger = logging.getLogger(__name__)

#: 单次调用最多注入几条凭据的兜底值（配置项缺失时使用）。
DEFAULT_MAX_INJECT_PER_CALL = 3

#: 规则未命中、按规则自己声明的策略回退到固定绑定时的流水结果。
#: 单独一个值是为了事后能查「规则其实一直没命中」。
RESULT_SUCCESS_FALLBACK = "success_fallback"


@dataclass(frozen=True)
class ResolveResult:
    """一次解析的结果。``ok=False`` 时 ``denial`` 说明是哪道闸门拦下的。"""

    ok: bool
    secret_id: str | None = None
    secret_key: str | None = None
    value: SensitiveValue | None = None
    denial: str | None = None
    detail: str = ""
    #: 这条绑定只取某个字段时给路径，调用方据此从明文里挑出子字段。
    #: 空串 = 整段给。
    value_path: str = ""
    #: ``text`` / ``json``。注入层据此判断「整段给」是否合法：结构化凭据整段注入
    #: 会把一整份 JSON 塞进参数或请求头，几乎总是配置错误。
    value_format: str = ""
    #: 规则声明「命中的凭据都得是这个模板」；空串 = 不限。
    value_template: str = ""
    #: ``credential``（密钥，须脱敏）| ``variable``（非敏感配置变量，不误打码）
    secret_type: str = "credential"
    #: 本次写下的使用流水 id；注入失败时调用方据此把那条流水改成失败。
    usage_id: str | None = None

    @property
    def denied(self) -> bool:
        return not self.ok


@dataclass
class Located:
    """定位结果。``secret_id`` 为空表示没找到可用凭据，``denial`` 说明原因。"""

    secret_id: str | None = None
    strategy: str = "fixed"
    fallback_used: bool = False
    denial: str | None = None
    detail: str = ""
    #: 这条绑定要求「只取某个字段」；空串 = 整段。
    #: 固定绑定与规则绑定都可以带：规则带的是一个**约定**——命中的凭据都取这个字段，
    #: 缺这个字段的那条会明确失败，而不是把整份 JSON 注进去。
    value_path: str = ""
    #: 规则声明的模板约束（只有规则策略会有）；空串 = 不限。
    value_template: str = ""


def _as_bool(raw, default: bool = False) -> bool:
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


DEFAULT_MAX_INJECT = 3


def _as_limit(raw, default: int = DEFAULT_MAX_INJECT) -> int:
    """单次注入上限。非法值退回默认，夹在 1..50 —— 0 会让所有注入静默失效，
    没有上限又等于关掉了这道闸门，两种极端都不该由一次手滑决定。"""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(1, min(value, 50))


def _to_record(row: UserSecret) -> SecretRecord:
    hosts = row.allowed_hosts or []
    scenarios = row.allowed_scenarios or []
    if not isinstance(hosts, (list, tuple)):
        hosts = []
    if not isinstance(scenarios, (list, tuple)):
        scenarios = []
    return SecretRecord(
        id=row.id,
        owner_scope=row.owner_scope or "user",
        owner_id=row.owner_id or "",
        secret_key=row.secret_key,
        secret_type=row.secret_type or "credential",
        status=row.status or "active",
        expires_at=row.expires_at,
        allowed_hosts=tuple(str(h) for h in hosts if h),
        allowed_scenarios=frozenset(str(s) for s in scenarios if s),
        previous_expires_at=row.previous_expires_at,
    )


class SecretResolver:
    """按执行主体解析单个槽位的凭据值。"""

    async def resolve(
        self,
        *,
        user_id: str,
        scene: str,
        consumer_type: str,
        consumer_id: str,
        slot: str,
        target_host: str | None = None,
        trace_id: str | None = None,
        conversation_id: str | None = None,
        dept_code: str | None = None,
        user_attrs: Mapping[str, Any] | None = None,
        rule_args: Mapping[str, Any] | None = None,
        preferred_secret_id: str | None = None,
        plain_cache: dict[str, str] | None = None,
        visible_cache: dict[tuple[str, str], list[Any]] | None = None,
        record_usage: bool = True,
    ) -> ResolveResult:
        """解析一个槽位。返回 ``ok=False`` 时调用方应走自己的默认值。

        ``plain_cache``：一次工具调用内多个槽位指向同一条凭据时（「一条凭据供多个参数」），
        解密只做一次。传同一个 dict 进来即可，作用域是单次调用——**不要**做成进程级缓存，
        那会让改完凭据后旧明文继续生效，也让明文在内存里留得比必要的久。
        定位、场景、域名、授权、审计每次都照跑，缓存的只有解密这一步。

        ``visible_cache``：一次工具调用内「我能看见哪些凭据」不会变（主键是
        user + dept），但每个槽位都会重新查一遍。多值配法下一个组 5 个参数就是
        5 次同样的查询，每次还带权限过滤与场景过滤——这是「一条凭据供多个参数」
        最明显的浪费点。同样只活在单次调用里：它缓的是**可见集合**，不含明文，
        也不含任何解密结果，所以不存在「改完凭据还拿着旧值」的问题。
        """
        if not user_id or not consumer_type or not consumer_id or not slot:
            return ResolveResult(ok=False, denial=DENY_BINDING, detail="missing identity")

        # naive UTC，与库里所有 datetime 同一口径。用 datetime.now() 的话，
        # 在东八区机器上 now 比 saved expires_at 快 8 小时，凭据会提前 8 小时失效。
        now = datetime.utcnow()

        try:
            async with AsyncSessionLocal() as session:
                located = await self._locate(
                    session,
                    consumer_type=consumer_type,
                    consumer_id=consumer_id,
                    slot=slot,
                    user_id=user_id,
                    dept_code=dept_code,
                    identity=user_attrs,
                    args=rule_args,
                    preferred_secret_id=preferred_secret_id,
                    scene=scene,
                    plain_cache=plain_cache,
                    visible_cache=visible_cache,
                )
                if located.denial:
                    return ResolveResult(
                        ok=False, denial=located.denial, detail=located.detail
                    )
                if not located.secret_id:
                    # 没有绑定 = 零授权。这不是错误，是常态：绝大多数工具本来就不带凭据。
                    return ResolveResult(ok=False, denial=DENY_BINDING)

                row = await session.get(UserSecret, located.secret_id)
                if row is None:
                    return ResolveResult(
                        ok=False, denial=DENY_BINDING, detail="secret row missing"
                    )

                record = _to_record(row)

                if record.is_system:
                    granted = await self._has_grant(session, record.id, user_id, dept_code, now)
                    if not granted:
                        if record_usage:
                            await self._log_usage(
                                session,
                                record,
                                user_id=user_id,
                                scene=scene,
                                consumer_type=consumer_type,
                                consumer_id=consumer_id,
                                slot=slot,
                                target_host=target_host,
                                trace_id=trace_id,
                                conversation_id=conversation_id,
                                result=DENY_GRANT,
                            )
                        return ResolveResult(
                            ok=False,
                            secret_id=record.id,
                            secret_key=record.secret_key,
                            denial=DENY_GRANT,
                        )

                platform_script, platform_external, _ = await self._platform_flags()
                user_script = await self._user_allows_script_env(session, user_id)

                context = SecretContext(
                    user_id=user_id,
                    scene=scene,
                    target_host=target_host,
                    dept_code=dept_code,
                    # 两层都开才允许：平台策略 × 用户偏好，任一为假即拒绝。
                    allow_script_env=platform_script and user_script,
                    allow_external_host=platform_external,
                )

                denial = evaluate_secret(record, context, now=now)
                if denial:
                    if record_usage:
                        await self._log_usage(
                            session,
                            record,
                            user_id=user_id,
                            scene=scene,
                            consumer_type=consumer_type,
                            consumer_id=consumer_id,
                            slot=slot,
                            target_host=target_host,
                            trace_id=trace_id,
                            conversation_id=conversation_id,
                            result=denial,
                        )
                    return ResolveResult(
                        ok=False,
                        secret_id=record.id,
                        secret_key=record.secret_key,
                        denial=denial,
                    )

                ciphertext = self._pick_ciphertext(row, now)
                if not ciphertext:
                    return ResolveResult(
                        ok=False,
                        secret_id=record.id,
                        secret_key=record.secret_key,
                        denial=DENY_BINDING,
                        detail="no ciphertext",
                    )

                plaintext = None
                if plain_cache is not None:
                    plaintext = plain_cache.get(record.id)
                if plaintext is None:
                    plaintext = self._decrypt(ciphertext)
                    if plain_cache is not None:
                        plain_cache[record.id] = plaintext

                usage_id = (
                    await self._log_usage(
                        session,
                        record,
                        user_id=user_id,
                        scene=scene,
                        consumer_type=consumer_type,
                        consumer_id=consumer_id,
                        slot=slot,
                        target_host=target_host,
                        trace_id=trace_id,
                        conversation_id=conversation_id,
                        # 回退命中单独记一个结果：事后能查出「规则其实一直没命中」。
                        result=(
                            RESULT_SUCCESS_FALLBACK if located.fallback_used else "success"
                        ),
                    )
                    if record_usage
                    else None
                )

                return ResolveResult(
                    ok=True,
                    secret_id=record.id,
                    secret_key=record.secret_key,
                    value=SensitiveValue(plaintext),
                    value_path=getattr(located, "value_path", "") or "",
                    value_format=(getattr(row, "value_format", None) or "text"),
                    value_template=(
                        getattr(located, "value_template", "") or ""
                    ),
                    secret_type=record.secret_type,
                    usage_id=usage_id,
                )
        except Exception as exc:  # noqa: BLE001 - 见模块 docstring 的 fail-closed 说明
            logger.warning(
                "[SecretResolver] 解析失败，按无凭据处理 consumer=%s/%s slot=%s user=%s: %s",
                consumer_type,
                consumer_id,
                slot,
                user_id,
                exc,
            )
            return ResolveResult(ok=False, denial=DENY_BINDING, detail="resolver error")

    async def list_keys_for_script(self, *, user_id: str, dept_code: str | None = None) -> list[dict[str, str]]:
        """列出这个用户在脚本里**取得到**的凭据标识。

        只给标识与显示名，不带任何值——否则一条 ``list`` 就把整池明文拉走了。
        过滤口径与 :meth:`resolve_by_key` 完全一致（可见集合 + 场景 + 两层开关 +
        状态 + 有效期），避免出现「list 里有、get 却拒绝」这种自相矛盾。

        为什么要它：脚本作者不可能记得住凭据标识的拼写，没有这个命令就只能靠猜，
        猜错的提示是「没有这条凭据」，看着像权限问题。
        """
        if not user_id:
            return []
        now = datetime.utcnow()
        try:
            async with AsyncSessionLocal() as session:
                visible = await self._visible_records(session, user_id, dept_code)
                platform_script, platform_external, _ = await self._platform_flags()
                user_script = await self._user_allows_script_env(session, user_id)
                context = SecretContext(
                    user_id=user_id,
                    scene=SCENE_SANDBOX_SCRIPT,
                    target_host=None,
                    dept_code=dept_code,
                    allow_script_env=platform_script and user_script,
                    allow_external_host=platform_external,
                )
                items: list[dict[str, str]] = []
                seen: set[str] = set()
                for row in visible:
                    record = _to_record(row)
                    # 同名 key（我的 + 授权给我的）在脚本里是**同一个名字**，
                    # 列两行只会让人以为可以二选一。与 resolve_by_key 同一口径：
                    # 任一候选通过就说明这个 key 可用。
                    if record.secret_key in seen:
                        continue
                    if record.is_system:
                        if not await self._has_grant(session, record.id, user_id, dept_code, now):
                            continue
                    if evaluate_secret(record, context, now=now):
                        continue
                    seen.add(record.secret_key)
                    items.append(
                        {
                            "key": record.secret_key,
                            "name": getattr(row, "name", "") or "",
                            "type": record.secret_type,
                        }
                    )
                items.sort(key=lambda item: item["key"])
                return items
        except Exception as exc:  # noqa: BLE001 - list 失败就当没有可用凭据
            logger.warning("[SecretResolver] 列出脚本可用凭据失败 user=%s: %s", user_id, exc)
            return []

    async def resolve_by_key(
        self,
        *,
        user_id: str,
        secret_key: str,
        scene: str,
        trace_id: str | None = None,
        conversation_id: str | None = None,
        dept_code: str | None = None,
        record_usage: bool = True,
    ) -> ResolveResult:
        """按 ``secret_key`` 直接取一条凭据——脚本通道专用。

        与 :meth:`resolve` 的差别只有「怎么定位」，其余全部复用：

        * 绑定表定位不了脚本。``sys_secret_bindings`` 的 ``consumer_id`` 是工具 id，
          而 skill 里的脚本没有这个身份；就算有，一个 skill 改名就失效。
        * 所以在**可见集合**里按 key 查（本人的 + 被授权给我的系统级），
          授权判定、解密、审计走同一条路径——两套取值逻辑早晚漂移。

        ``scene`` 由调用方给（脚本通道是 ``sandbox_script``），判定时与
        ``script_env`` 等价：勾了任一个都算「允许脚本用」。

        ``record_usage=False``：Bash 执行后为了脱敏会按 key **再取一次**（值不落任何
        存储，只在内存里过一遍做掩码）。那一次不是用户行为，记流水会把统计搞乱。
        """
        if not user_id or not secret_key:
            return ResolveResult(ok=False, denial=DENY_BINDING, detail="missing identity")

        # naive UTC，与库里所有 datetime 同一口径（见 resolve 里的说明）。
        now = datetime.utcnow()

        # 列宽是硬约束：slot 是 String(128)，而 secret_key 本身就能有 128 字符，
        # 拼上 "key:" 就超了；consumer_id 是 String(36)，会话 id 可以更长。
        # 溢出会被 _log_usage 吞掉，表现为**审计流水静默丢失**。
        usage_consumer_id = (conversation_id or "")[:36]
        slot = f"key:{secret_key}"[:128]

        try:
            async with AsyncSessionLocal() as session:
                visible = await self._visible_records(session, user_id, dept_code)
                # 同一个 key 可能既有我自己的、又有管理员授权给我的（`list_visible_secrets`
                # 已按「个人优先」排好）。**逐条判定、取第一条能通过的**——只取第一条就
                # 下结论会出现「list 里看得到、get 却拒绝」，两者必须同一套规则。
                candidates = [
                    item
                    for item in visible
                    if getattr(item, "secret_key", None) == secret_key
                ]
                if not candidates:
                    # 不写流水：连凭据都没定位到，写了也只是 noise，且 secret_id 无从填。
                    return ResolveResult(
                        ok=False, denial=DENY_NOT_FOUND, detail="secret not visible"
                    )

                platform_script, platform_external, _ = await self._platform_flags()
                user_script = await self._user_allows_script_env(session, user_id)

                context = SecretContext(
                    user_id=user_id,
                    scene=scene,
                    # 脚本自己发请求，平台没有出站可校验：target_host 恒为 None，
                    # 域名白名单在这个场景里不适用（见 policy.evaluate_secret）。
                    target_host=None,
                    dept_code=dept_code,
                    allow_script_env=platform_script and user_script,
                    allow_external_host=platform_external,
                )

                last_denial: str | None = None
                last_record: SecretRecord | None = None

                for row in candidates:
                    record = _to_record(row)

                    if record.is_system:
                        granted = await self._has_grant(
                            session, record.id, user_id, dept_code, now
                        )
                        if not granted:
                            last_denial, last_record = DENY_GRANT, record
                            continue

                    denial = evaluate_secret(record, context, now=now)
                    if denial:
                        last_denial, last_record = denial, record
                        continue

                    ciphertext = self._pick_ciphertext(row, now)
                    if not ciphertext:
                        last_denial, last_record = DENY_BINDING, record
                        continue

                    plaintext = self._decrypt(ciphertext)
                    usage_id = (
                        await self._log_usage(
                            session,
                            record,
                            user_id=user_id,
                            scene=scene,
                            consumer_type=CONSUMER_SCRIPT,
                            consumer_id=usage_consumer_id,
                            slot=slot,
                            target_host=None,
                            trace_id=trace_id,
                            conversation_id=conversation_id,
                            result="success",
                        )
                        if record_usage
                        else None
                    )
                    return ResolveResult(
                        ok=True,
                        secret_id=record.id,
                        secret_key=record.secret_key,
                        value=SensitiveValue(plaintext),
                        value_format=(getattr(row, "value_format", None) or "text"),
                        value_template=(getattr(row, "value_template", "") or ""),
                        usage_id=usage_id,
                    )

                # 同名候选全部被拒：只记一条流水（挂着「最后看的那条」），
                # 逐条记会把一次失败写成好几行。
                final_denial = last_denial or DENY_NOT_FOUND
                if last_record is not None and record_usage:
                    await self._log_usage(
                        session,
                        last_record,
                        user_id=user_id,
                        scene=scene,
                        consumer_type=CONSUMER_SCRIPT,
                        consumer_id=usage_consumer_id,
                        slot=slot,
                        target_host=None,
                        trace_id=trace_id,
                        conversation_id=conversation_id,
                        result=final_denial,
                    )
                return ResolveResult(
                    ok=False,
                    secret_id=(last_record.id if last_record is not None else None),
                    secret_key=secret_key,
                    denial=final_denial,
                )
        except Exception as exc:  # noqa: BLE001 - 同 resolve：fail-closed
            logger.warning(
                "[SecretResolver] 按 key 取值失败，按无凭据处理 key=%s user=%s: %s",
                secret_key,
                user_id,
                exc,
            )
            return ResolveResult(ok=False, denial=DENY_BINDING, detail="resolver error")

    async def script_channel_open(self, *, user_id: str) -> bool:
        """脚本通道的两层开关是否都开着。

        给 ``/internal/script-credential/list`` 用：返回空列表时，用户分不清是
        「一条凭据都没有」还是「开关没开」。两者要做的事完全不同，所以接口得能
        把原因说出来，而不是只给一个空结果。
        """
        if not user_id:
            return False
        try:
            async with AsyncSessionLocal() as session:
                platform_script, _, _ = await self._platform_flags()
                user_script = await self._user_allows_script_env(session, user_id)
                return bool(platform_script and user_script)
        except Exception as exc:  # noqa: BLE001 - 查不到就按「关闭」处理
            logger.warning("[SecretResolver] 读取脚本通道开关失败: %s", exc)
            return False

    async def mark_usage_failed(self, usage_id: str | None, reason: str) -> None:
        """把一条已经写成 success 的流水改成失败。

        解密成功、但注入这一步失败（引用解不开、字段在凭据里不存在、结构化却没选
        字段）时，流水上的 success 是**假的**：统计会把「配置错了」算成「用得好」，
        排查的人也会以为这条凭据一直正常。所以让注入层回头改这一条，
        而不是再补记一条——否则「一次调用」在报表里会变成两条。
        """
        if not usage_id:
            return
        try:
            async with AsyncSessionLocal() as session:
                row = await session.get(SecretUsageLog, usage_id)
                if row is None:
                    return
                row.result = reason or "reference_unresolved"
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - 审计失败不该反过来影响调用
            logger.warning("[SecretResolver] 回写流水失败 %s: %s", usage_id, exc)

    # ── 内部 ────────────────────────────────────────────────────────────

    async def _locate(
        self,
        session,
        *,
        consumer_type: str,
        consumer_id: str,
        slot: str,
        user_id: str,
        dept_code: str | None,
        identity: Mapping[str, Any] | None = None,
        args: Mapping[str, Any] | None = None,
        preferred_secret_id: str | None = None,
        rows: Sequence[Any] | None = None,
        visible: Sequence[Any] | None = None,
        scene: str | None = None,
        plain_cache: dict[str, str] | None = None,
        visible_cache: dict[tuple[str, str], list[Any]] | None = None,
    ) -> Located:
        """选出这次要用的凭据。**层间**个人优先，**层内**规则优先。

        ``on_miss=fail`` 时绝不继续往下取固定绑定（同层、跨层都不取）——否则
        「回退」就成了默认行为，配错的规则永远没人发现。
        """
        from app.services.secrets.locator import (
            RuleError,
            build_candidates,
            parse_rule,
            pick_match,
        )

        if rows is None:
            rows = await self._bindings_for_slot(
                session, consumer_type, consumer_id, slot, user_id
            )
        if not rows:
            return Located(denial=None)  # 交给调用方按「无绑定」处理

        async def _visible() -> Sequence[Any]:
            """可见集合：一次调用内只查一遍。

            它只取决于 (user_id, dept_code)，和槽位无关；多值配法下同一个组里
            5 个参数会走到这里 5 次，每次都是同样的权限过滤查询。
            """
            key = (user_id, dept_code or "")
            if visible_cache is not None and key in visible_cache:
                return visible_cache[key]
            got = await self._visible_records(session, user_id, dept_code)
            if visible_cache is not None:
                visible_cache[key] = list(got)
            return got

        layers: list[list[Any]] = []
        mine = [b for b in rows if (b.bound_by_user_id or "") == user_id]
        glob = [b for b in rows if (b.bound_by_user_id or "") == ""]
        if mine:
            layers.append(mine)
        if glob:
            layers.append(glob)

        for layer in layers:
            rule_binding = next((b for b in layer if (b.strategy or "fixed") == "rule"), None)
            fixed_binding = next((b for b in layer if (b.strategy or "fixed") != "rule"), None)

            if rule_binding is None:
                if fixed_binding is not None and fixed_binding.secret_id:
                    return Located(
                        secret_id=fixed_binding.secret_id,
                        strategy="fixed",
                        value_path=getattr(fixed_binding, "value_path", "") or "",
                    )
                continue

            # 坏规则时 spec 为 None，wanted 保持空列表：细节文案要能安全降级
            spec = None
            wanted: list[str] = []
            try:
                spec = parse_rule(rule_binding.rule_json)
            except RuleError as exc:
                # 坏规则按未命中处理：不崩、不静默换人，交由 on_miss 语义
                logger.warning("[SecretLocator] 规则不合法，按未命中处理: %s", exc)

            if spec is not None:
                wanted = build_candidates(spec, identity=identity, args=args)
                if wanted:
                    if visible is None:
                        visible = await _visible()
                    # 规则声明的模板约束：结构不符当作**没命中**，绝不拿另一种结构的
                    # 凭据去按字段取值——那只会在取字段时失败，或者更糟：恰好同名但
                    # 含义不同的字段被静默注进去。
                    #
                    # 约束要参与**候选筛选**而不是挑中后再否掉：按 name 匹配时可能有多条
                    # 同名不同模板的凭据，先挑中一条再判不符，会让本该命中的那条永远轮不到。
                    tpl_wanted = getattr(spec, "value_template", "") or ""
                    # 先剔掉「这个场景用不了」和「已经过期」的候选，再做模板约束与匹配。
                    # 只在 field 分支里判是不够的：target=name / category / secret_key
                    # 一样会让一条不可用的凭据先胜出、随后被判 DENY_SCENARIO /
                    # DENY_EXPIRED，把后面真正能用的那条挡住——用户只看到「凭据不可用」，
                    # 完全想不到是被一条根本不该参与匹配的抢了位置。
                    pool = [
                        record
                        for record in visible
                        if _record_is_candidate(record, _now_utc(), scene)
                    ]
                    if tpl_wanted:
                        pool = [
                            record
                            for record in pool
                            if (getattr(record, "value_template", None) or "") == tpl_wanted
                        ]
                    field_value = (
                        field_value_resolver(
                            spec.target_field, scene=scene, plain_cache=plain_cache
                        )
                        if getattr(spec, "target", "") == "field"
                        else None
                    )
                    if field_value is not None and len(pool) > 200:
                        # 按字段值匹配要把候选整批解密。数量异常时先留个痕，
                        # 免得「调用变慢」查到最后是一条规则把所有人凭据都解了一遍。
                        logger.warning(
                            "[SecretLocator] 按字段值匹配的候选过多（%s 条），"
                            "consumer=%s/%s slot=%s",
                            len(pool), consumer_type, consumer_id, slot,
                        )
                    hit, used = pick_match(spec, wanted, pool, field_value=field_value)
                    if hit is None and tpl_wanted:
                        logger.info(
                            "[SecretLocator] 规则要求模板 %s，可见候选中没有结构相符的凭据 "
                            "consumer=%s/%s slot=%s 候选=%s",
                            tpl_wanted,
                            consumer_type,
                            consumer_id,
                            slot,
                            len(pool),
                        )
                    if hit is not None:
                        logger.info(
                            "[SecretLocator] 规则命中 consumer=%s/%s slot=%s wanted=%s hit=%s",
                            consumer_type,
                            consumer_id,
                            slot,
                            used,
                            getattr(hit, "secret_key", "?"),
                        )
                        if preferred_secret_id and str(preferred_secret_id) != str(
                            getattr(hit, "id", "") or ""
                        ):
                            # 模型也给了编号，但规则命中优先。以前这里是静默的，
                            # 结果「模型推错了」永远发现不了：编号被忽略、不报错、
                            # 也不影响这次的返回值。
                            logger.info(
                                "[SecretLocator] 规则命中，忽略模型选择 consumer=%s/%s "
                                "slot=%s rule=%s model_choice_id=%s",
                                consumer_type,
                                consumer_id,
                                slot,
                                getattr(hit, "secret_key", "?"),
                                preferred_secret_id,
                            )
                        return Located(
                            secret_id=getattr(hit, "id", None),
                            strategy="rule",
                            # 规则也能约定「都取这个字段」，缺字段的那条会明确失败
                            value_path=getattr(rule_binding, "value_path", "") or "",
                            value_template=tpl_wanted,
                        )

            # —— 未命中：只看规则自己声明的策略，绝不默认回退
            on_miss = getattr(spec, "on_miss", "fail") if spec is not None else "fail"
            if on_miss == "fallback_fixed" and fixed_binding is not None and fixed_binding.secret_id:
                logger.info("[SecretLocator] 规则未命中，回退本层固定绑定 slot=%s", slot)
                return Located(
                    secret_id=fixed_binding.secret_id,
                    strategy="fixed",
                    fallback_used=True,
                    value_path=getattr(fixed_binding, "value_path", "") or "",
                )
            if on_miss == "model" and preferred_secret_id:
                if visible is None:
                    visible = await _visible()
                chosen = next(
                    (s for s in visible if getattr(s, "id", None) == preferred_secret_id),
                    None,
                )
                if chosen is not None:
                    tpl_wanted = getattr(spec, "value_template", "") or ""
                    if tpl_wanted and (
                        (getattr(chosen, "value_template", None) or "") != tpl_wanted
                    ):
                        # 模型挑的那条结构不符：按未命中处理，别让它带着 value_path
                        # 去取另一种结构的字段
                        logger.info(
                            "[SecretLocator] 模型选的凭据模板不符，已拒绝 slot=%s 期望=%s 实际=%s",
                            slot,
                            tpl_wanted,
                            getattr(chosen, "value_template", None) or "（未声明）",
                        )
                    else:
                        # 取值字段来自规则本身（规则是这条绑定配的，模型只补「哪一条」）
                        return Located(
                            secret_id=preferred_secret_id,
                            strategy="model_choice",
                            value_path=getattr(rule_binding, "value_path", "") or "",
                            value_template=tpl_wanted,
                        )
                logger.warning(
                    "[SecretLocator] 模型选的凭据不在可见集合内，已拒绝 slot=%s choice=%s",
                    slot,
                    preferred_secret_id,
                )

            # 「让模型挑」没挑成时也要查一次可见集合：不查的话下面报出来的
            # 候选数恒为 0，而用户看到的却是「你能看见 3 条凭据」——两者对不上。
            if getattr(spec, "on_miss", "") == "model" and visible is None:
                visible = await _visible()
            return Located(
                denial=DENY_RULE_MISS,
                detail=self._miss_detail(
                    spec, wanted, args, visible, chosen=preferred_secret_id
                ),
            )

        return Located(denial=None)

    @staticmethod
    def _miss_detail(
        spec: Any,
        wanted: list[str],
        args: Any,
        visible: Any,
        chosen: str | None = None,
    ) -> str:
        """规则未命中时给用户看的那句话。

        「要找 arg:username」这种说法只在**有值**时成立；入参根本没提供时，
        用户看到的应该是「入参 username 没有值」，而不是一个参数名——后者读起来
        像「系统拿 username 去找了但没找到」，实际是压根没拿到可以比的东西。
        多值凭据下这条尤其常见：规则的来源参数如果本身是凭据参数，它被移出了
        模型可见参数，入参里永远不会有值。
        """
        count = len(visible or [])
        if spec is None:
            return "规则不合法，按未命中处理（请重新配置这条规则）"
        # 只对**纯模型挑选**（没有 key_source）走这一支。
        # 「按 arg:to 匹配、挑不到时让模型挑」也是 on_miss=model，但它有明确的
        # 匹配动作——此时最该说的是「入参 to 是什么值、为什么没对上」，把它盖成
        # 「让模型挑没挑成」等于把唯一的排查线索扔掉。
        if getattr(spec, "on_miss", "") == "model" and not getattr(spec, "key_source", ""):
            # 这一支没有「要找什么」：值来自模型的编号字段，不是从入参变形的。
            # 走下面那条通用分支会拼出「（要找 ）」——一个空占位，用户看不出
            # 是「模型没挑」还是「挑的没用」，只能去翻日志。
            if chosen:
                return (
                    f"规则未命中：模型挑了凭据 {chosen}，但它不在你可见（且模板相符）的"
                    f"候选里，可见候选 {count} 条。可能是编号填错、那条凭据已停用/过期，"
                    f"或者模板对不上"
                )
            if count:
                return (
                    f"规则未命中：这条绑定配的是「让模型挑」，但这次调用没有给出选择"
                    f"（可见候选 {count} 条）。模型侧应该回填一个编号字段；"
                    f"如果不想让模型参与，把「挑不到时」改成直接报错或回退固定凭据"
                )
            return (
                "规则未命中：这条绑定配的是「让模型挑」，但你能看到的凭据里没有"
                "符合模板的候选，模型也就无从挑。请检查这条规则选的内容模板"
            )
        if spec.is_arg_key:
            arg_name = spec.arg_name or ""
            raw = (args or {}).get(arg_name) if arg_name else None
            if raw is None or raw == "":
                # 候选数在这里没有意义：没有值就根本没去查可见集合，
                # 说「可见候选 0 条」会让用户以为库里真的没有凭据。
                return (
                    f"规则未命中：入参 {arg_name or '?'} 没有值，没有可比较的东西。"
                    f"如果这个参数由凭据提供，它不会出现在入参里——规则要从"
                    f"模型填写的参数取值"
                )
            # 加引号：值为空格/空串时，裸着显示就是一片空白，看不出问题在哪
            shown = f"{arg_name}={_preview_arg(arg_name, raw)!r}"
            if not wanted:
                return f"规则未命中：入参 {shown} 变形后为空，没有可比较的东西"
            # 「要找」是从同一个值变形来的，入参敏感时它也是明文，一起打码
            target = "***" if _is_sensitive_arg(arg_name) else wanted[0]
            return f"规则未命中（入参 {shown} → 要找 {target}），可见候选 {count} 条"
        target = wanted[0] if wanted else spec.key_source
        return f"规则未命中（要找 {target}），可见候选 {count} 条"

    @staticmethod
    async def _pick_binding(
        session,
        consumer_type: str,
        consumer_id: str,
        slot: str,
        user_id: str,
    ) -> SecretBinding | None:
        """取生效的绑定；个人绑定覆盖全局绑定。"""
        stmt = (
            select(SecretBinding)
            .where(
                SecretBinding.consumer_type == consumer_type,
                SecretBinding.consumer_id == consumer_id,
                SecretBinding.slot == slot,
                or_(
                    # 全局绑定：迁移后用空串，迁移前是 NULL，两种都要认。
                    # 必须分开写 or_：`IN (NULL, '')` 对 NULL 求值结果是 NULL
                    # 而不是 TRUE，匹配不到 `x IS NULL` 的行。
                    SecretBinding.bound_by_user_id.is_(None),
                    SecretBinding.bound_by_user_id == "",
                    SecretBinding.bound_by_user_id == user_id,
                ),
            )
            # 个人绑定排前面：同一槽位既被管理员全局绑定、又被本人绑定过时，
            # 应以本人的为准（否则用户改了等于没改）。
            .order_by(
                and_(
                    SecretBinding.bound_by_user_id.isnot(None),
                    SecretBinding.bound_by_user_id != "",
                ).desc()
            )
            .limit(1)
        )
        return (await session.execute(stmt)).scalars().first()

    @staticmethod
    async def _bindings_for_slot(
        session,
        consumer_type: str,
        consumer_id: str,
        slot: str,
        user_id: str,
    ) -> list[SecretBinding]:
        """取该槽位的全部候选绑定（本人的 + 全局的），个人优先、规则优先。"""
        # 个人技能（consumer_type='skill' 且 consumer_id='personal:...'）严格仅取本人绑定，
        # 绝不读取 bound_by_user_id='' / NULL 的全局行，防止跨用户静默注入。
        is_personal_skill = (
            consumer_type == CONSUMER_SKILL
            and str(consumer_id or "").startswith("personal:")
        )
        owner_cond = (
            SecretBinding.bound_by_user_id == user_id
            if is_personal_skill
            else or_(
                SecretBinding.bound_by_user_id.is_(None),
                SecretBinding.bound_by_user_id == "",
                SecretBinding.bound_by_user_id == user_id,
            )
        )
        stmt = (
            select(SecretBinding)
            .where(
                SecretBinding.consumer_type == consumer_type,
                SecretBinding.consumer_id == consumer_id,
                SecretBinding.slot == slot,
                owner_cond,
            )
            .order_by(
                and_(
                    SecretBinding.bound_by_user_id.isnot(None),
                    SecretBinding.bound_by_user_id != "",
                ).desc(),
                (SecretBinding.strategy == "rule").desc(),
            )
        )
        return list((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def _visible_records(session, user_id: str, dept_code: str | None) -> Sequence[Any]:
        """可见集合：本人的 + 被授权的系统级。规则只在这个集合里匹配。"""
        from app.services.secrets.center import list_visible_secrets

        return await list_visible_secrets(
            session, user_id=user_id, dept_code=dept_code, only_active=True
        )

    @staticmethod
    async def _has_grant(
        session,
        secret_id: str,
        user_id: str,
        dept_code: str | None,
        now: datetime,
    ) -> bool:
        """系统级凭据是否授权给了这个用户。"""
        conditions = [
            and_(SecretGrant.grantee_type == GRANTEE_USER, SecretGrant.grantee_id == user_id),
            # 全体授权不比对 grantee_id：它不指向任何实体
            SecretGrant.grantee_type == GRANTEE_ALL,
        ]
        if dept_code:
            conditions.append(
                and_(SecretGrant.grantee_type == GRANTEE_DEPT, SecretGrant.grantee_id == dept_code)
            )
        stmt = (
            select(SecretGrant.id)
            .where(
                SecretGrant.secret_id == secret_id,
                or_(*conditions) if len(conditions) > 1 else conditions[0],
                or_(SecretGrant.expires_at.is_(None), SecretGrant.expires_at > now),
            )
            .limit(1)
        )
        return (await session.execute(stmt)).first() is not None

    @staticmethod
    async def _platform_flags() -> tuple[bool, bool, int]:
        """平台策略（三层开关的第 ① 层）。读配置失败时用最保守的默认值。

        第三个返回值是「单次调用最多注入几条」。它**必须真的生效**：界面上写着
        「防止一次请求把全部凭据一起带走」，如果代码不读这个值，用户会以为有闸门
        而实际没有——那比不提供这个参数更糟。
        """
        from app.services.config_service import ConfigService

        try:
            configs = await ConfigService.get_all_from_db()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SecretResolver] 读取平台凭据策略失败，按最严格默认值处理: %s", exc)
            return False, False, DEFAULT_MAX_INJECT

        def _value(key: str):
            meta = configs.get(key) if isinstance(configs, dict) else None
            if isinstance(meta, dict):
                return meta.get("value")
            return meta

        return (
            _as_bool(_value("secret_policy_allow_script_env"), default=False),
            _as_bool(_value("secret_policy_allow_external_host"), default=True),
            _as_limit(_value("secret_policy_max_inject_per_call")),
        )

    @staticmethod
    async def _user_allows_script_env(session, user_id: str) -> bool:
        """用户偏好（第 ② 层）。没有记录 = 不允许。"""
        pref = await session.get(SecretUserPref, user_id)
        return bool(pref and pref.allow_script_env)

    @staticmethod
    def _pick_ciphertext(row: UserSecret, now: datetime) -> str | None:
        """轮换双写窗口内优先用新值，新值已过期才回退到旧值。"""
        if row.value_encrypted and (row.expires_at is None or row.expires_at > now):
            return row.value_encrypted
        if row.previous_value_encrypted and (
            row.previous_expires_at is None or row.previous_expires_at > now
        ):
            return row.previous_value_encrypted
        return row.value_encrypted

    @staticmethod
    def _decrypt(ciphertext: str) -> str:
        from app.utils.encryption import get_api_key_manager

        return get_api_key_manager().decrypt_api_key(ciphertext)

    @staticmethod
    async def _log_usage(
        session,
        record: SecretRecord,
        *,
        user_id: str,
        scene: str,
        consumer_type: str,
        consumer_id: str,
        slot: str,
        target_host: str | None,
        trace_id: str | None,
        conversation_id: str | None,
        result: str,
    ) -> str | None:
        """写使用流水，返回流水 id。失败只告警——审计不能反过来阻断业务。

        返回 id 是为了让调用方在**后续**步骤失败时（引用解析不出来、字段取不到）
        把这条流水改成失败：先记 success 再没人管，统计上会把「配置错了」算成「用得好」。
        """
        usage_id = str(uuid.uuid4())
        try:
            session.add(
                SecretUsageLog(
                    id=usage_id,
                    secret_id=record.id,
                    secret_key_snapshot=record.secret_key,
                    owner_scope=record.owner_scope,
                    trace_id=trace_id,
                    conversation_id=conversation_id,
                    user_id=user_id,
                    scene=scene,
                    consumer_type=consumer_type,
                    consumer_id=consumer_id,
                    slot=slot,
                    target_host=normalize_host(target_host) or None,
                    result=result,
                )
            )
            await session.commit()
            return usage_id
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SecretResolver] 写使用流水失败 %s: %s", record.secret_key, exc)
            return None

# ── 按凭据字段值匹配：取值器 ─────────────────────────────────────────────
#
# 放在模块级而不是 SecretResolver 的静态方法里：试算接口
# （``POST /secrets/locate-preview``）也要用它。试算如果拿不到取值器，
# 就会一律按未命中报——真实调用却命中——把配置者彻底带偏。


def field_value_resolver(
    field: str,
    scene: str | None = None,
    plain_cache: dict[str, str] | None = None,
) -> Callable[[Any], str | None]:
    """按凭据内某个字段的值匹配时用的取值器：解密 → 解析 JSON → 取字段。

    只有 ``target="field"`` 才走这里。key / name / category 都是凭据表上的列，
    直接读就行；字段值必须解密，所以这条路径比普通规则重得多——一条规则会让
    整批候选都过一遍解密。

    解不开、不是 JSON、字段不存在、值是对象/数组、凭据当前不可用——一律当作
    「这条取不到」，继续看下一条。单条坏数据不该让整次解析失败，更不能因此把
    别处的凭据注进去。

    **注意这条路径会解密每一份可见候选。** 对「别人授权给我用的系统级凭据」
    来说，这相当于给了调用方一个等值探测口子：配一条规则、传一个值，就能从
    命中与否反推那条凭据的某个字段是不是这个值。前提是他本来就有该凭据的
    使用授权（规则只在可见集合里挑），而且每次试探都会走正常 resolve 路径、
    在凭据流水里留下记录，事后可追。要收紧的话，收紧点在这里。

    结果按凭据 id 记忆：一条规则最多 3 个模板，每个模板都会重放一遍候选列表，
    不记的话同一批凭据会被反复解密三遍。

    ``plain_cache`` 与 ``resolve`` 是同一份（明文按凭据 id）：一次工具调用里若有好几个
    参数都配了按字段匹配的规则，不共用的话每条规则都会把所有候选重新解密一遍。
    """
    key = (field or "").strip()
    cache: dict[str, str | None] = {}

    def _remember(record_id: str, value: str | None) -> str | None:
        if record_id:
            cache[record_id] = value
        return value

    def resolve(record: Any) -> str | None:
        if not key:
            return None
        record_id = str(getattr(record, "id", "") or "")
        if record_id and record_id in cache:
            return cache[record_id]

        now = datetime.utcnow()
        # 整条凭据都过期的不参与匹配。否则它可能凭字段值胜出，随后被
        # evaluate_secret 判过期拒绝，把后面真正可用的那条挡住——顺序决定谁先被看到，
        # 而用户只会看到「凭据不可用」，完全想不到是被一条过期的抢了位置。
        if not _record_is_usable(record, now, scene):
            return _remember(record_id, None)
        try:
            # naive UTC：库里所有 datetime 都是这个口径（见 resolve 里 now 的注释）。
            # 用带时区的 now 去和 expires_at 比会抛 TypeError，被下面的兜底吞掉，
            # 表现成「规则永远未命中」——排查时完全看不出来。
            ciphertext = SecretResolver._pick_ciphertext(record, now)
            if not ciphertext:
                return _remember(record_id, None)
            # 与 resolve 共用明文缓存。key 用原始 record.id（resolve 那边就是它），
            # 不能拿下面 str() 过的 record_id 去查——类型不同，永远 miss。
            raw_id = getattr(record, "id", None)
            plain = plain_cache.get(raw_id) if plain_cache is not None else None
            if plain is None:
                plain = SecretResolver._decrypt(ciphertext)
                if plain_cache is not None and raw_id is not None:
                    plain_cache[raw_id] = plain
        except Exception:  # noqa: BLE001 - 单条坏数据不该让整次匹配失败
            logger.debug("[SecretLocator] 候选凭据解密失败，跳过", exc_info=True)
            return _remember(record_id, None)

        try:
            node: Any = json.loads(plain)
        except (TypeError, ValueError):
            return _remember(record_id, None)
        # 点号当路径：正则允许 ``auth.username``，只看顶层键会让嵌套凭据
        # 配得出规则却永远取不到值。数组下标与 references.pick_field_typed
        # 同语义（``items.0.id``），否则同一份路径在引用解析里能取、在规则里取不到。
        for part in key.split("."):
            if isinstance(node, dict):
                node = node.get(part)
            elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
                node = node[int(part)]
            else:
                return _remember(record_id, None)
            if node is None:
                return _remember(record_id, None)
        if node is None or isinstance(node, (dict, list)):
            # 只有标量适合跟入参比：整段对象拿去和字符串比永远不等
            return _remember(record_id, None)
        # 与 header / 环境变量侧同一套字符串化口径：bool 给 true/false、
        # 465.0 给 465。各写一份 str() 会让同一条凭据在两边比出不同结果。
        return _remember(record_id, stringify_field_value(node))

    return resolve


def _now_utc() -> datetime:
    """库里所有 datetime 都是 naive UTC，比较前统一到同一个口径。"""
    return datetime.utcnow()


def _scene_allows(scopes: Any, scene: str | None) -> bool:
    """与 policy.evaluate_secret 同口径的场景判定（script_env 与 sandbox_script 等价）。"""
    if not scene:
        return True
    if not isinstance(scopes, (list, tuple, set, frozenset)):
        return False
    allowed = {str(s) for s in scopes if s}
    if scene in SCRIPT_SCENES:
        return bool(allowed & set(SCRIPT_SCENES))
    return scene in allowed


def _record_is_candidate(row: Any, now: datetime, scene: str | None = None) -> bool:
    """这条凭据值不值得参与匹配：场景放行 + 至少有一份没过期的密文。

    与 ``_record_is_usable`` 的区别：**不要求密文非空**。按 name / category /
    secret_key 匹配只读元数据，跟值解不解得开无关；把密文也要求上，会让一条
    元数据完全匹配的凭据被无声跳过。
    """
    if not _scene_allows(getattr(row, "allowed_scenarios", None), scene):
        return False
    expires = getattr(row, "expires_at", None)
    if expires is None or expires > now:
        return True
    # 轮换双写窗口：新值过期但旧值还在有效期内，凭据整体仍可用
    prev_expires = getattr(row, "previous_expires_at", None)
    return bool(getattr(row, "previous_value_encrypted", None)) and (
        prev_expires is None or prev_expires > now
    )


def _record_is_usable(row: Any, now: datetime, scene: str | None = None) -> bool:
    """凭据现在能不能用：场景放行 + 还有可用密文（轮换过渡期内旧值仍有效）。

    场景也要在这里判。只在 evaluate_secret 里判的话，一条「不给这个场景用」的
    凭据会凭字段值先胜出、随后被判拒绝，把后面真正能用的那条挡住——用户只看到
    「凭据不可用」，完全想不到是被一条根本不该参与匹配的抢了位置。
    口径与 policy 一致：``allowed_scenarios`` 为空即不授权任何场景。
    """
    if not _scene_allows(getattr(row, "allowed_scenarios", None), scene):
        return False
    if getattr(row, "value_encrypted", None) and (
        getattr(row, "expires_at", None) is None or row.expires_at > now
    ):
        return True
    if getattr(row, "previous_value_encrypted", None) and (
        getattr(row, "previous_expires_at", None) is None
        or row.previous_expires_at > now
    ):
        return True
    return False


secret_resolver = SecretResolver()
