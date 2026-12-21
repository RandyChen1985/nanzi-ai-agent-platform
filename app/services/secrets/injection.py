"""注入接线：把「解析出来的凭据」放进真正发出去的那条请求里。

``resolver.py`` 只负责判定和取值，这一层负责**落在哪个字段上**。目前接了
两个场景：

* ``api_tool`` —— 通用 API 工具的请求头（``generic_api._perform_request``）
* ``mcp``      —— MCP 出站请求头（``mcp_client`` 建会话时）

两个场景都遵守同一条规则：**只填「本来就没有值」的位置**。手填了真实值的
header 一律不动——用户既然手写了，说明他要的就是那个值；想换成凭据中心的值，
先把那格清空再绑定。

脚本 env 与定时任务还没接，原因写在 ``docs/superpowers/specs/`` 的分期里：
脚本能 ``print(os.environ)``，值一旦进子进程就没有任何技术手段能拦住它回显，
必须在「凭据中心已经稳定跑一段时间」之后再开，而且默认关。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Mapping
from urllib.parse import urlparse

from app.services.secrets.policy import (
    CONSUMER_API_TOOL,
    CONSUMER_MCP,
    DENY_BINDING,
    SCENE_API_TOOL,
    SCENE_MCP,
    resolve_api_tool_slot,
)
from app.services.secrets.redact import register_injected
from app.services.secrets.references import (
    CREDENTIAL_REF_PATTERN,
    ReferenceError,
    has_secret_reference,
    pick_field,
    pick_field_typed,
    render_references,
    stringify_field_value,
)
from app.services.secrets.resolver import secret_resolver
from app.services.ai.tools.tool_credentials import (
    CREDENTIAL_PLACEHOLDER_PREFIX,
    unbound_reason,
)

logger = logging.getLogger(__name__)

#: 这些值等于「这里还没填」，值得去解析绑定的凭据来补。
_EMPTY_MARKERS = frozenset({"", "****", "******", "••••••••••••"})

#: 拒绝原因 → 给人看的一句话。
#:
#: 光在日志里记一笔是不够的：调用方拿到的是对方的 401，看不出是自己那条凭据
#: **过期了**还是**被停用了**。所以注入层要把原因带回去，拼进最终错误信息。
DENIAL_REASONS = {
    "disabled": "凭据已停用",
    "expired": "凭据已过期",
    "denied_by_scenario": "这条凭据没有授权给当前场景",
    "denied_by_host": "目标域名不在白名单里",
    "denied_by_grant": "凭据还没有授权给你",
    "denied_by_script_policy": "平台或你的偏好关闭了「允许脚本读取凭据」",
    "denied_by_binding": "没有找到绑定",
    # 脚本 helper 按名字取值时找不到：名字写错，或者这条凭据不在你的可见集合里。
    "not_found": "没有这条凭据，或它不在你可见的范围内",
    # 规则没匹配上：这不是「没绑」，也不是「凭据坏了」，而是「按这次的值找不到
    # 对应的那条」——文案要说清是哪一步，否则用户只会去翻凭据状态。
    "rule_miss": "匹配规则没有找到对应凭据",
    # 引用语法（${secret:key.field}）的三类失败。刻意不复用「凭据没填」：
    # 用户看到「凭据没填」只会去绑一次，而真正要改的是引用里的 key 或字段名。
    "reference_mismatch": "引用里的凭据与这个槽位绑定的不是同一条",
    "reference_field_missing": "引用指向的字段在凭据里不存在",
    "reference_not_json": "凭据值是单值，不能按字段取用",
    "reference_bad_syntax": "引用语法写错了",
    # 走到这里说明「这个头根本没有绑定」：值里写着引用，却没有任何槽位来解析它。
    # 和上面三类不同——那三类是绑了但取不到，这两条是压根没绑。
    "reference_unbound": "这个请求头里的凭据引用没有绑定",
    "credential_unbound": "这个请求头里的凭据占位符没有绑定",
    # 结构化凭据整段注入：注进去的是一份 JSON，对方只会回「格式错误」。
    # 单独一个原因，是因为用户的动作很明确——去绑定点一下「取用字段」。
    "structured_without_path": "这条凭据是结构化的，但没指定取哪个字段",
    # 远端 schema 声明了数字/布尔，凭据里那个字段的值转不过去（如端口填成了「四百」）。
    # 不复用「凭据没填」：凭据确实在，要改的是那条凭据里字段的写法。
    "type_mismatch": "凭据里这个字段的值转不成参数声明的类型",
    # 调用方没有收集拒绝原因时的兜底：至少别把它记成成功
    "reference_unresolved": "凭据取到了，但没取出要注入的值",
    # Skill Bash 作用域注入安全门禁拦截（防止命令串联探测 env）
    "denied_by_command_guard": "命令包含串联或环境变量探测指令，安全门禁拒绝自动注入",
}


#: 每种拒绝对应要做什么。只写「为什么」没用——用户按「检查状态」去查，
#: 而真正要改的是域名白名单或场景勾选，两者根本不在同一个页面。
DENIAL_HINTS = {
    "denied_by_host": "请编辑这条凭据的「域名白名单」放行目标域名（填 * 表示不限）",
    "denied_by_scenario": "请在这条凭据上勾选对应的使用场景",
    "denied_by_grant": "请管理员把这条凭据授权给你（部门或全体）",
    "disabled": "请到凭据中心把它重新启用",
    "expired": "请轮换或重新创建这条凭据",
    "denied_by_script_policy": "请让管理员打开平台的脚本读取策略，并在你的偏好里也打开",
    "not_found": "核对凭据标识是否写错；用 nanzi-credential list 看看有哪些可用的",
    "rule_miss": (
        "请检查这条参数的匹配规则：这次入参的值要和某条凭据的 key 一致；"
        "也可以在规则里把「挑不到时」改成回退固定凭据"
    ),
    "reference_mismatch": (
        "引用里写的是别的凭据标识：先把这个槽位绑到引用的那条，或把引用改成已绑定凭据的标识"
    ),
    "reference_field_missing": "把引用里的字段名改成凭据里真实存在的键（可以在凭据详情的 JSON 预览里核对）",
    "reference_not_json": "这条凭据是单值（token / PEM），不能写 .字段；要么去掉引用里的字段，要么改存成结构化凭据",
    "reference_bad_syntax": "引用形如 ${secret:凭据标识.字段名}，字段名只能是字母数字下划线连字符或数组下标",
    "reference_unbound": "给这个请求头的槽位绑一条凭据（绑定后引用才会被解析），或把值里的 ${secret:...} 删掉",
    "structured_without_path": (
        "到这个槽位的绑定里选「取用字段」（如 host / password）；"
        "确实要注入整份 JSON 请显式勾选「整段 JSON」"
    ),
    "credential_unbound": "给这个请求头的槽位绑一条凭据，或把 ${CREDENTIAL:...} 占位符删掉",
    "type_mismatch": (
        "核对凭据里这个字段的值：数字参数要能转成数字（如 465），"
        "布尔参数只能是 true / false；也可以把这个参数改回让模型填"
    ),
    # 兜底原因：调用方没把具体拒绝原因透上来（或运行时异常被吞掉），用户能做的
    # 只有先重试；仍然失败时，最可能是绑定指向的字段在凭据里是空值。
    "reference_unresolved": (
        "先重试一次（这条是没拿到具体原因时的兜底）；仍失败请核对该槽位绑定的凭据字段是否为空值"
    ),
    "denied_by_command_guard": (
        "请以单条直接执行脚本的方式调用 Skill（例如 `python3 skills/<id>/scripts/run.py`），"
        "不要在同条命令中串联 `&&` / `;` / `|` 或执行 `env` / `printenv`"
    ),
}


def denial_text(reason: str | None) -> str:
    if not reason:
        return "未绑定凭据"
    return DENIAL_REASONS.get(reason, reason)


def denial_hint(reason: str | None) -> str:
    """这条拒绝该怎么修。认不出的原因返回空串，调用方自行兜底。"""
    if not reason:
        return "请先到凭据中心绑定一条凭据"
    return DENIAL_HINTS.get(reason, "")


def _flag_unresolved_references(
    headers: Mapping[str, Any], denials: dict[str, str] | None
) -> None:
    """替换完还留着字面量占位符的头，记一条拒绝。

    「没绑定」对**没写占位符**的头是常态（绝大多数 Header 本来就不绑凭据），
    所以 ``_record`` 才刻意忽略 ``denied_by_binding``。但**值里写着** ``${secret:...}``
    或 ``${CREDENTIAL:...}`` 就不一样了：那是用户明确要求注入，却没配绑定或者
    绑错了。这时绝不能把它当普通字符串发给外部服务——对方要么 401，要么把这个
    字面量存进自己的日志，而用户完全看不出问题出在自己漏绑了一条凭据。
    """
    if denials is None:
        return
    # denials 里已有的键来自**绑定槽位**（``header:authorization``），这里的键来自
    # **配置里的 Header 名**（``Authorization``）。大小写不一致时 setdefault 拦不住，
    # 会同时冒出「凭据已停用」和「没有绑定」两条互相矛盾的拒绝原因。
    seen = {str(key).lower() for key in denials}
    for raw_name, value in (headers or {}).items():
        reason = unbound_reason(value)
        if not reason:
            continue
        slot_key = f"header:{raw_name}"
        if slot_key.lower() in seen:
            continue
        denials[slot_key] = reason
        seen.add(slot_key.lower())


def _record(
    denials: dict[str, str] | None,
    slot: str,
    reason: str | None,
    detail: str = "",
    details: dict[str, str] | None = None,
) -> None:
    """把「这个槽位为什么没注入」记下来，由调用方决定怎么报。

    **不记「没有绑定」**：那是常态（绝大多数 header 本来就不绑凭据），记下来会
    让调用方误以为出了问题。调用方关心的是「绑了却用不了」——停用、过期、
    场景不符、域名不在白名单。
    """
    if denials is None or reason in (None, "denied_by_binding"):
        return
    # 存**原始 code**：调用方可能想按原因给不同的修复建议（域名白名单 vs 场景勾选），
    # 存成人话就再也分不出来了。展示时用 denial_text()。
    denials[slot] = reason
    # 规则未命中时 `detail` 里写着「要找的是什么值」（如 mail.a@b.com）。
    # 不带出去的话，用户只看到「匹配规则没有找到对应凭据」，完全想不到是自己的
    # 入参拼出来跟凭据 key 对不上。
    if details is not None and detail:
        details[slot] = detail


def _looks_unfilled(value: Any) -> bool:
    """判断一个 header 值是不是「待填」。"""
    if value is None:
        return True
    text = str(value).strip()
    if text in _EMPTY_MARKERS:
        return True
    # 两种形态都算待填：整段占位符 `${CREDENTIAL:key}`，以及带认证方案前缀的片段
    # `Bearer ${CREDENTIAL:key}`。只判 startswith 的话后者会被当成「用户手填的真值」
    # 原样发出去——而 header 编辑器保留前缀时生成的恰好就是这种。
    if text.startswith(CREDENTIAL_PLACEHOLDER_PREFIX) or CREDENTIAL_REF_PATTERN.search(text):
        return True
    # ${secret:key.field} 是「指向某条凭据的字段」，同样属于待填。
    # 注意必须整段包含判断：`Bearer ${secret:...}` 这类前缀拼接也要识别出来，
    # 否则这格会被当成「用户手填的值」原样发出去。
    if has_secret_reference(text):
        return True
    # 全是掩码字符（前端回显的脱敏值）
    return bool(text) and set(text) <= {"*", "•"}


# 公开别名：给 /platform-targets 等外围展示口径复用，确保「可绑定空位」与运行时注入口径一致
is_header_value_unfilled = _looks_unfilled


def _render_reference(
    original: Any,
    plain: str,
    *,
    secret_key: str | None,
    slot: str,
    denials: dict[str, str] | None,
    value_path: str | None = "",
    value_format: str = "",
) -> str | None:
    """把槽位原值里的 ``${secret:key.field}`` 换成取值结果。

    返回 ``None`` 表示这个槽位**不该注入**：调用方保留原值不动，交给「凭据未填」
    的既有报错路径把问题说出来。绝不退回整段明文——把含所有密码的 JSON 塞进
    ``Authorization`` 头，比直接失败危险得多。
    """
    if not has_secret_reference(original):
        # 没有字段级引用时，绑定声明的 value_path 就是「取哪一部分」的唯一依据。
        # 两者同时存在时以**引用**为准：它比绑定更具体（同一条凭据可以给不同槽位
        # 各自取不同字段），绑定层只是没有引用可写时的兜底。
        picked = _apply_value_path(
            plain, value_path, slot=slot, denials=denials, value_format=value_format
        )
        # 本函数对外只有一种失败表达（None = 不注入），哨兵到这里收口
        if picked is _MISSING:
            return None
        text = str(original)
        if CREDENTIAL_REF_PATTERN.search(text):
            # 占位符可能只是值的一部分（``Bearer ${CREDENTIAL:x}``）：只替换那一截，
            # 认证方案原样保留。整段返回会把 ``Bearer `` 吃掉，对方看到的是裸 token。
            rendered = CREDENTIAL_REF_PATTERN.sub(lambda _m: str(picked), text)
            register_injected(rendered)
            return rendered
        return picked
    picked_values: list[str] = []
    try:
        rendered = render_references(
            str(original),
            known_key=secret_key or "",
            plaintext=plain,
            collect=picked_values,
        )
    except ReferenceError as exc:
        logger.warning(
            "[SecretInject] %s 的引用解析失败（%s）: %s", slot, exc.kind, exc.detail or "-"
        )
        _record(denials, slot, exc.kind)
        return None
    # 三样都进脱敏池：整段明文、取出的单个字段值、带前缀的渲染结果。
    # 只登记整段是不够的——远端回显的通常是「invalid token: <字段值>」。
    for value in picked_values:
        register_injected(value)
    register_injected(rendered)
    return rendered


def host_of(url: str | None) -> str | None:
    """从 URL 模板里取出目标域名，供域名白名单校验。"""
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    return parsed.hostname or None


def _current_user(user_info: Mapping[str, Any] | None) -> tuple[str, str]:
    """取 (user_id, dept_code)。显式传入优先，否则按项目既有顺序读上下文。

    读法与 ``user_placeholders.current_user_variables`` 保持一致：先
    ``AgentContext.user_dimensions``（后台执行、定时任务的载体），再
    ``current_user_info``（HTTP 请求的载体）。

    只读一处是不够的：两条链路各自只设其中一个。漏掉的那条不会报错，只会
    拿不到 user_id，于是绑定全部解析失败、工具退回「凭据没填」——症状看起来
    像用户没配凭据，实际是上下文没接上。
    """
    if user_info:
        return (
            str(user_info.get("user_id") or ""),
            str(user_info.get("dept_code") or ""),
        )

    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        dimensions = getattr(context, "user_dimensions", None) if context else None
        if dimensions:
            # dimensions 是展平的：key 直接是 user_id / dept_code，不是嵌套结构
            uid = dimensions.get("user_id")
            if uid in (None, ""):
                uid = dimensions.get("id")
            if uid not in (None, ""):
                return str(uid), str(dimensions.get("dept_code") or "")
    except Exception:  # noqa: BLE001
        logger.debug("[SecretInject] 读取 AgentContext 用户维度失败", exc_info=True)

    try:
        from app.utils.context import current_user_info

        info = current_user_info.get() or {}
        return (
            str(info.get("user_id") or ""),
            str(info.get("dept_code") or ""),
        )
    except Exception:  # noqa: BLE001 - 没有上下文就是没有，不用报错
        return "", ""


def _context_user_identity() -> dict[str, Any]:
    """兜底身份字段：与 :func:`_current_user` 用同一套来源、同一套优先级。

    只看 ``user_info`` 是不够的。运行时（对话、定时任务、委派子代理）根本不传
    ``user_info``，身份只存在于 ``AgentContext.user_dimensions`` /
    ``current_user_info``；而管理台「试跑」会显式传当前登录用户。少这一层兜底，
    按 ``user.email`` 这类属性命中的定位规则就变成「试跑能过、真实对话报凭据
    没填」——症状看起来像用户没配凭据，实际是上下文没接上。
    """
    merged: dict[str, Any] = {}

    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        dimensions = getattr(context, "user_dimensions", None) if context else None
        if isinstance(dimensions, Mapping):
            merged.update(dimensions)
            # dimensions 是展平的：key 直接是 user_id，主键本身叫 id
            if merged.get("user_id") in (None, ""):
                merged["user_id"] = dimensions.get("id")
    except Exception:  # noqa: BLE001
        logger.debug("[SecretInject] 读取 AgentContext 用户维度失败", exc_info=True)

    try:
        from app.utils.context import current_user_info

        info = current_user_info.get() or {}
        if isinstance(info, Mapping):
            for key, value in info.items():
                if merged.get(key) in (None, ""):
                    merged[key] = value
    except Exception:  # noqa: BLE001 - 没有上下文就是没有，不用报错
        logger.debug("[SecretInject] 读取 current_user_info 失败", exc_info=True)

    return merged


def _current_user_attrs(user_info: Mapping[str, Any] | None) -> dict[str, str]:
    """身份字段：身份类键来源（``user.email`` 等）从这里取值。

    只挑规则可能用到的几个，不把整个 ``user_info`` 塞进解析器——那会把 token、
    权限等无关字段一起带进日志上下文。

    ``user_info`` 优先（试跑显式传入）；若未跨用户则缺的字段可用上下文兜底，
    如果显式传入了不同于上下文 ``user_id`` 的其他用户，则隔离上下文避免属性串号。
    """
    ctx_info = _context_user_identity()
    if not user_info:
        info: dict[str, Any] = ctx_info
    else:
        explicit_uid = user_info.get("user_id")
        if explicit_uid in (None, ""):
            explicit_uid = user_info.get("id")
        ctx_uid = ctx_info.get("user_id")
        # 传入了与上下文不同的显式 user_id 时，禁止继承上下文中另一位用户的 dept_code/email
        if (
            explicit_uid not in (None, "")
            and ctx_uid not in (None, "")
            and str(explicit_uid) != str(ctx_uid)
        ):
            info = {}
        else:
            info = dict(ctx_info)
        info.update({key: value for key, value in user_info.items() if value not in (None, "")})

    attrs: dict[str, str] = {}
    for key in ("email", "user_name", "username", "real_name", "dept_code", "user_id"):
        value = info.get(key)
        if value in (None, "") or isinstance(value, bool):
            continue
        # user_id 在 User 表里是整型，按 str 收下：规则里的占位符一律是字符串，
        # 之前只收 str 会把 user_id 整个丢掉。
        attrs[key] = value if isinstance(value, str) else str(value)
    # user_name 与 username 是历史双写，统一成规则里的名字
    if "user_name" not in attrs and "username" in attrs:
        attrs["user_name"] = attrs["username"]
    return attrs


def _current_trace_id() -> str | None:
    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        return getattr(context, "trace_id", None) if context else None
    except Exception:  # noqa: BLE001
        return None


def _current_conversation_id() -> str | None:
    """当前会话 id。

    使用流水里 trace_id 只能定位到「哪一次调用」，排查「用户说这条凭据用不了」
    真正需要的是回到那次对话——而这条链路之前**从来没传过** conversation_id，
    表里那一列对注入产生的水流永远是 NULL。凭据详情的「使用记录」因此只能
    显示时间，点不回会话。
    """
    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        return getattr(context, "conversation_id", None) if context else None
    except Exception:  # noqa: BLE001
        return None


async def _max_inject_per_call() -> int:
    """单次调用最多注入几条凭据（平台策略 ``secret_policy_max_inject_per_call``）。

    这个值以前只写在系统参数页上、没有任何代码读它——界面上写着「防止一次请求
    把全部凭据一起带走」，实际一条不限。配置项不生效比没有更危险：它给出的是
    虚假的安全感。读失败退回默认 3，绝不放行。
    """
    from app.services.secrets.resolver import DEFAULT_MAX_INJECT, SecretResolver

    try:
        _, _, limit = await SecretResolver._platform_flags()
        return limit
    except Exception:  # noqa: BLE001
        logger.warning("[SecretInject] 读取注入条数上限失败，按默认值处理", exc_info=True)
        return DEFAULT_MAX_INJECT


async def apply_api_tool_bindings(
    config: Any,
    headers: dict[str, str],
    *,
    user_info: Mapping[str, Any] | None = None,
    denials: dict[str, str] | None = None,
    denial_details: dict[str, str] | None = None,
) -> dict[str, str]:
    """把绑定的凭据填进 API 工具的请求头。

    只处理「值是空的 / 是 ``${CREDENTIAL:...}`` 占位符」且有绑定记录的 header。
    任何异常都只告警、返回原 headers——凭据中心挂了不能把工具调用一起拖下水，
    它会退回「凭据未填」的既有报错路径，用户能看到明确原因。
    """
    # 局部兜底：调用方可以不传 denials（默认 None），但流水表要记的是**真实**
    # 拒因（structured_without_path / reference_field_missing …）。_record 在
    # denials 为 None 时什么都不写，最后 mark_usage_failed 就只能退回通用码
    # "reference_unresolved"，事后看不出到底配错了哪里。
    if denials is None:
        denials = {}
    if not headers:
        return headers

    # 「一条凭据供多个参数」时，同一份凭据在一次调用里只解密一次。
    # 作用域是这次调用：不进进程级缓存，改完凭据立刻生效，明文也不留在内存里。
    plain_cache: dict[str, str] = {}
    # 可见集合在同一层内对每个槽位都一样，查一次就够了。多值配法下「一条凭据
    # 供 5 个参数」原本要跑 5 次同样的权限过滤查询。
    visible_cache: dict[tuple[str, str], list] = {}
    user_id, dept_code = _current_user(user_info)
    user_attrs = _current_user_attrs(user_info)
    if not user_id:
        return headers

    target = host_of(getattr(config, "url_template", None))
    trace_id = _current_trace_id()
    conversation_id = _current_conversation_id()
    resolved = dict(headers)
    limit = await _max_inject_per_call()
    injected = 0

    for name in list(resolved):
        if injected >= limit:
            logger.warning(
                "[SecretInject] API 工具 %s 命中注入上限 %s 条，其余 header 不再注入",
                getattr(config, "name", "?"),
                limit,
            )
            break
        if not _looks_unfilled(resolved.get(name)):
            continue
        try:
            result = await secret_resolver.resolve(
                user_id=user_id,
                scene=SCENE_API_TOOL,
                consumer_type=CONSUMER_API_TOOL,
                consumer_id=str(getattr(config, "id", "") or ""),
                slot=f"header:{name}",
                target_host=target,
                trace_id=trace_id,
                conversation_id=conversation_id,
                dept_code=dept_code,
                user_attrs=user_attrs,
                plain_cache=plain_cache,
                visible_cache=visible_cache,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SecretInject] API 工具 %s 的 %s 解析失败: %s", getattr(config, "name", "?"), name, exc)
            continue

        if result.ok and result.value is not None:
            plain = result.value.reveal()
            register_injected(plain)
            rendered = _render_reference(
                resolved.get(name),
                plain,
                secret_key=result.secret_key,
                slot=f"header:{name}",
                denials=denials,
                value_path=getattr(result, "value_path", ""),
                value_format=getattr(result, "value_format", ""),
            )
            if rendered is None:
                # 解密成功但渲染失败：这条流水已经记成 success 了，得改回来
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    (denials or {}).get(f"header:{name}") or "reference_unresolved",
                )
                continue
            resolved[name] = rendered
            injected += 1
        else:
            # 「没有绑定」是常态，不必刷日志；其它拒绝原因值得记一笔，
            # 否则用户只会看到「凭据没填」，完全不知道是域名/场景/授权拦下的。
            if result.denial not in (None, "denied_by_binding"):
                logger.info(
                    "[SecretInject] API 工具 %s 的 %s 被拒绝: %s",
                    getattr(config, "name", "?"),
                    name,
                    result.denial,
                )
            # 原因要带回调用层：停用/过期和「没绑」看起来都是「值是空的」，
            # 但用户要做的动作完全不同。
            _record(
                denials,
                f"header:{name}",
                result.denial,
                detail=getattr(result, "detail", "") or "",
                details=denial_details,
            )

    return resolved

class _Missing:
    """「没取到值」。字段值本身可能就是 JSON ``null``，用 ``None`` 兼作失败信号
    会把正常的 null 判成引用失败——参数注入拿不到这个区别就没法办。"""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - 只为调试时看得懂
        return "<missing>"


_MISSING = _Missing()


def _json_loads(text: str) -> Any:
    """解析 JSON 文本。``json`` 在这个模块里一直是函数内局部导入，这里收口一次。"""
    import json

    return json.loads(text)


def declared_param_type(spec: Any) -> str | None:
    """从 JSON Schema 的参数声明里取出类型名。

    兼容三种形态：
    - 标量 ``{"type": "integer"}``；
    - JSON Schema 联合数组 ``{"type": ["integer", "null"]}``；
    - Pydantic v2 / FastMCP 的 Optional 联合 ``{"anyOf": [{"type": "integer"}, {"type": "null"}]}``。
    """
    if not isinstance(spec, dict):
        return None
    declared = spec.get("type")
    if isinstance(declared, list):
        for candidate in ("string", "integer", "number", "boolean"):
            if candidate in declared:
                return candidate
        return None
    if isinstance(declared, str):
        return declared
    variants = spec.get("anyOf") or spec.get("oneOf")
    if isinstance(variants, list):
        for variant in variants:
            if isinstance(variant, dict) and variant.get("type") != "null":
                sub = declared_param_type(variant)
                if sub:
                    return sub
    return None


def coerce_to_declared_type(value: Any, declared: str | None) -> tuple[Any, str | None]:
    """把凭据里取出的值转成远端参数声明的类型，返回 ``(值, 错误码)``。

    配置期已经放开「数字/布尔参数可以由凭据提供」，运行期就必须补齐这一步：
    凭据里的字段可能存成 ``"465"``，而远端声明的是 ``integer``，原样塞过去会在
    对方那里判类型不符——那个 400 出现在工具调用栈里，用户根本看不出问题在凭据。

    只做**窄转换**，不做解释性猜测：``"465" → 465``、``"1.5" → 1.5``、
    ``"true" → True``。转不了就返回错误码让调用方拒绝注入，*不*退回原值硬塞。

    对象/数组不转换：凭据里那段 JSON 的结构不一定符合对方的嵌套 schema，
    硬转只会在远端解析阶段失败，比早一步失败更难查。
    """
    if declared is None:
        # 没声明类型：维持改动前的行为，原样交给对方
        return value, None
    if declared == "string":
        return stringify_field_value(value), None
    if declared == "integer":
        if isinstance(value, bool):
            return int(value), None
        if isinstance(value, int):
            return value, None
        if isinstance(value, float):
            return (int(value), None) if float(value).is_integer() else (value, "type_mismatch")
        try:
            return int(str(value).strip()), None
        except ValueError:
            # "465.0" 在整数语义下应当拒绝，而不是悄悄取整
            return value, "type_mismatch"
    if declared == "number":
        if isinstance(value, bool):
            return int(value), None
        if isinstance(value, (int, float)):
            return value, None
        text = str(value).strip()
        try:
            return int(text), None
        except ValueError:
            pass
        try:
            return float(text), None
        except ValueError:
            return value, "type_mismatch"
    if declared == "boolean":
        if isinstance(value, bool):
            return value, None
        text = str(value).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True, None
        if text in ("false", "0", "no", "off"):
            return False, None
        return value, "type_mismatch"
    # object / array / null 等：配置期已经拦掉，运行时原样传，不在这里发明规则
    return value, None


def _apply_value_path(
    plain: str,
    value_path: str | None,
    *,
    slot: str,
    denials: dict[str, str] | None = None,
    value_format: str = "",
    typed: bool = False,
    register: bool = True,
) -> Any:
    """按绑定声明的字段路径从明文里取出子字段。

    ``value_path`` 为空表示整段给，原样返回——**唯独结构化凭据不行**：把一整份 JSON
    注进某个参数或请求头几乎总是配置错误，对方只会回「格式错误」，而排查时看不出
    是这里出的问题。所以空路径 + json 直接记拒绝，让「未选字段」这件事自己报出来。

    取不到时返回 :data:`_MISSING` 并记一条拒绝——**绝不退回整段明文**：把整段 JSON
    注进密码参数，失败点会跑到调用方那里，而且比「取不到」暴露得更多。

    为什么不用 ``None`` 表示失败：JSON 里 ``"proxy": null`` 是合法取值，
    参数注入把它当作「取不到」会凭空失败一次；header 侧另有把 None 字符串化成
    空串的约定，两边语义不同，必须分开表达。

    ``typed=True`` 给参数注入用（MCP 参数 / JSON body）：`port: 465` 必须作为数字
    交给对方，变成 `"465"` 会被 schema 判类型不符。header 与环境变量天生是文本，
    用默认的字符串化。
    """
    path = (value_path or "").strip()
    if not path:
        if (value_format or "") == "json":
            _record(denials, slot, "structured_without_path")
            return _MISSING
        return plain
    try:
        picked = pick_field_typed(plain, tuple(path.split(".")))
    except ReferenceError as exc:
        # not_json / field_missing：都是配置与数据不一致，得让人看见
        _record(denials, slot, exc.kind)
        return _MISSING
    as_text = stringify_field_value(picked)
    # 脱敏池只收字符串：比对时按文本出现，非字符串先序列化；
    # 对非敏感的 variable 类型或由调用方统一管理脱敏作用域的链路，允许传 register=False。
    if register:
        register_injected(as_text)
    return picked if typed else as_text


def _keep_auth_scheme(rendered: str, original: Any) -> str:
    """给裸 token 补回认证方案前缀。

    MCP 的「固定 Token」入口只让用户填 token，``Bearer`` 由后端拼
    （``resolve_mcp_auth_headers``）。改走凭据中心后这条规则断了：原 headers 里
    没有 Authorization 时 ``_render_reference`` 直接返回凭据本身，用户看到的是
    「验证用旧 Token 能过、实际调用 401」。

    只在**确实没有方案**时补：``Basic dXNlcjpwYXNz`` 这种自带方案的（含空格）
    原样保留，凭据本身就是完整头（``Bearer xxx``）的也一样。
    """
    text = str(rendered or "")
    if not text:
        return text
    # 自带方案的形态：`<scheme> <value>`，两类都含空格
    if " " in text.strip():
        return text
    prev = str(original or "").strip()
    if not prev:
        # 原 headers 里根本没有这个头——正是「从固定 Token 切到凭据」的场景，
        # 固定 Token 那条路会自动拼 Bearer，这里得对齐
        return f"Bearer {text}"
    if "${" in prev or "${".upper() in prev.upper():
        # 用户显式写了占位符：他要的就是那一段原样替换，别替他加方案
        return text
    if " " in prev:
        # 原值带方案但没写占位符（靠 value_path 取值），沿用原方案
        return f"{prev.split(' ', 1)[0]} {text}"
    return text

async def apply_api_tool_param_bindings(
    config: Any,
    params: dict[str, Any],
    *,
    method: str,
    user_info: Mapping[str, Any] | None = None,
    denials: dict[str, str] | None = None,
    denial_details: dict[str, str] | None = None,
) -> dict[str, Any]:
    """把「声明为来自凭据」的参数补上值。

    header 是配置里的固定行，绑定天然；参数不行——它的值由模型运行时填，
    平台分不清「模型没填」和「模型编了一个值」。所以只有那些在
    ``x-nanzi-system-params`` 里标了 ``source: credential`` 的参数才走这里，
    它们同时已从模型可见的 properties 里消失，模型既看不到也改不了。

    槽位按 HTTP 语义落成 ``query:名字``（GET）或 ``body:名字``（其它方法），
    和绑定表里存的一致。
    """
    # 局部兜底：调用方可以不传 denials（默认 None），但流水表要记的是**真实**
    # 拒因（structured_without_path / reference_field_missing …）。_record 在
    # denials 为 None 时什么都不写，最后 mark_usage_failed 就只能退回通用码
    # "reference_unresolved"，事后看不出到底配错了哪里。
    if denials is None:
        denials = {}
    from app.services.ai.tools.system_params import credential_param_names
    from app.services.secrets.locator import choice_field

    # 「一条凭据供多个参数」时，同一份凭据在一次调用里只解密一次。
    # 作用域是这次调用：不进进程级缓存，改完凭据立刻生效，明文也不留在内存里。
    plain_cache: dict[str, str] = {}
    # 可见集合在同一层内对每个槽位都一样，查一次就够了。多值配法下「一条凭据
    # 供 5 个参数」原本要跑 5 次同样的权限过滤查询。
    visible_cache: dict[tuple[str, str], list] = {}
    names = credential_param_names(getattr(config, "parameter_schema", None))
    if not names:
        return params

    user_id, dept_code = _current_user(user_info)
    user_attrs = _current_user_attrs(user_info)
    if not user_id:
        return params

    url_template = getattr(config, "url_template", None)
    target = host_of(url_template)
    trace_id = _current_trace_id()
    conversation_id = _current_conversation_id()
    resolved = dict(params)
    limit = await _max_inject_per_call()
    injected = 0

    # 模型可能通过编号字段指定用哪条（「挑不到时=让模型挑」）。编号由
    # ``list_my_credentials`` 给出，两边用同一套排序（secret_key → id）。
    # 只有规则未命中且 ``on_miss=model`` 时解析层才会采纳，规则命中时会被忽略。
    #
    # 这段与 MCP 工具参数那条链路（``apply_mcp_arg_bindings``）逐位一致。少了它，
    # API 工具参数配 ``on_miss=model`` 就是「模型想挑也没有字段可填」，规则一未命中
    # 必然失败——而界面上看起来这个选项是生效的。
    choices = {
        name: str(params.get(choice_field(name)) or "").strip()
        for name in names
        if str(params.get(choice_field(name)) or "").strip()
    }
    preferred = (
        await _resolve_choices(choices, user_id=user_id, dept_code=dept_code)
        if choices
        else {}
    )

    for name in names:
        slot = resolve_api_tool_slot(name=name, method=method, url_template=url_template)
        if injected >= limit:
            logger.warning(
                "[SecretInject] API 工具 %s 命中注入上限 %s 条，参数 %s 未注入",
                getattr(config, "name", "?"), limit, name,
            )
            break
        try:
            result = await secret_resolver.resolve(
                user_id=user_id,
                scene=SCENE_API_TOOL,
                consumer_type=CONSUMER_API_TOOL,
                consumer_id=str(getattr(config, "id", "") or ""),
                # 槽位由这里推，不写死前缀：POST /refund/{applicant} 里的
                # applicant 是 path 参数，不是 body 字段。
                slot=slot,
                target_host=target,
                trace_id=trace_id,
                conversation_id=conversation_id,
                dept_code=dept_code,
                # 参数级注入：模型填的其余参数就是规则的匹配来源。
                # 去掉凭据参数自身——用一条凭据决定另一条会形成依赖环。
                rule_args={k: v for k, v in params.items() if k != name},
                user_attrs=user_attrs,
                preferred_secret_id=preferred.get(name),
                plain_cache=plain_cache,
                visible_cache=visible_cache,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[SecretInject] API 工具 %s 的参数 %s 解析失败: %s",
                getattr(config, "name", "?"), name, exc,
            )
            continue

        if result.ok and result.value is not None:
            plain = result.value.reveal()
            register_injected(plain)
            # 绑定只取某个字段时先挑出来：参数值是模型看不见的整值，没有
            # 「引用占位符」可渲染，因此不走 _render_reference。
            picked = _apply_value_path(
                plain,
                getattr(result, "value_path", ""),
                slot=slot,
                denials=denials,
                value_format=getattr(result, "value_format", ""),
                # 参数值要交给对方的 schema 校验，数字/布尔/数组都得是原类型
                typed=True,
            )
            if picked is _MISSING:
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    (denials or {}).get(slot) or "reference_unresolved",
                )
                continue
            resolved[name] = picked
            injected += 1
            if preferred.get(name) and result.secret_id == preferred.get(name):
                # 采纳了模型的选择。留一条日志才会有「这次到底谁选的凭据」的
                # 答案——否则规则未命中、模型补位成功时，从外部完全看不出区别。
                logger.info(
                    "[SecretInject] API 工具 %s 的参数 %s 采纳模型选择的凭据",
                    getattr(config, "name", "?"),
                    name,
                )
        else:
            if result.denial not in (None, "denied_by_binding"):
                logger.info(
                    "[SecretInject] API 工具 %s 的参数 %s 被拒绝: %s",
                    getattr(config, "name", "?"), name, result.denial,
                )
            _record(
                denials, slot, result.denial,
                detail=getattr(result, "detail", "") or "",
                details=denial_details,
            )

    return resolved


def _get_case_insensitive(headers: Mapping[str, Any], name: str) -> Any:
    """按 Header 名取值，忽略大小写。取不到返回 None。"""
    if name in headers:
        return headers[name]
    lowered = name.lower()
    for key, value in headers.items():
        if str(key).lower() == lowered:
            return value
    return None


def _set_case_insensitive(headers: dict[str, str], name: str, value: str) -> None:
    """按大小写不敏感写入：命中已有 key 就覆盖它，否则新增。

    槽位名来自绑定表、Header 名来自服务配置，两者大小写不保证一致
    （``header:x-tenant`` vs ``X-Tenant``）。不一致时若直接 ``headers[name] = value``，
    对端会收到两个名字只差大小写的 Header，值是哪个全看它怎么解析。
    """
    for existing in list(headers):
        if existing.casefold() == name.casefold():
            headers[existing] = value
            return
    headers[name] = value


async def _apply_system_global_mcp_bindings(
    server: Any,
    headers: dict[str, str],
    *,
    denials: dict[str, str],
    denial_details: dict[str, str] | None,
    used: dict[str, Any] | None,
) -> dict[str, str]:
    """后台巡检（无操作者 user_id）解析平台 MCP 上管理员绑定的全局系统凭据。

    只认满足全部四个条件的绑定：
    1. 目标服务为平台公共服务（``scope == 'global'``）；
    2. 绑定行是全局绑定（``bound_by_user_id`` 为空 / NULL）且策略为 ``fixed``；
    3. 凭据本身是系统级共享凭据（``owner_scope == 'system'``），绝不触碰任何个人凭据；
    4. 完整通过 ``evaluate_secret``（状态/过期/场景 ``mcp``/域名白名单）校验，并注册进脱敏池。

    刻意**不**做授权拦截：用户态解析系统凭据会判「是否 grant 给该用户」，巡检没有
    操作者可比对，阻断会让存量平台服务的探测仅因缺一条 grant 就变红，而真实调用
    本来就已是 ``denied_by_grant``。零授权的系统凭据只打一条 WARNING 留痕。
    """
    from datetime import datetime
    from sqlalchemy import or_, select

    from app.core.orm import AsyncSessionLocal
    from app.models.secret import SecretBinding, SecretGrant, UserSecret
    from app.services.secrets.policy import SecretContext, evaluate_secret
    from app.services.secrets.resolver import SecretResolver, _to_record

    if getattr(server, "scope", None) != "global":
        _flag_unresolved_references(headers, denials)
        return headers
    server_id = str(getattr(server, "id", "") or "")
    if not server_id:
        _flag_unresolved_references(headers, denials)
        return headers

    resolved = dict(headers or {})
    target = host_of(getattr(server, "sse_url", None))
    now = datetime.utcnow()
    try:
        _, platform_external, _ = await SecretResolver._platform_flags()
        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(SecretBinding, UserSecret)
                    .join(UserSecret, UserSecret.id == SecretBinding.secret_id)
                    .where(
                        SecretBinding.consumer_type == CONSUMER_MCP,
                        SecretBinding.consumer_id == server_id,
                    )
                )
            ).all()
            # 授权：用户态解析系统凭据前会判「这条是否 grant 给了该用户」，后台巡检
            # 没有可比对的操作者，只认「至少授权给了某个范围」。这里只用来**告警**，
            # 不阻断注入（见下方零 grant 分支）：阻断会让存量平台服务的探测因为缺
            # 一条 grant 突然变红，而真实调用本来就已经是 denied_by_grant。
            secret_ids = [row.id for _binding, row in rows]
            granted_secret_ids: set[str] = set()
            if secret_ids:
                granted_secret_ids = {
                    str(value)
                    for value in (
                        await session.execute(
                            select(SecretGrant.secret_id)
                            .where(
                                SecretGrant.secret_id.in_(secret_ids),
                                or_(
                                    SecretGrant.expires_at.is_(None),
                                    SecretGrant.expires_at > now,
                                ),
                            )
                            .distinct()
                        )
                    ).scalars().all()
                }
    except Exception as exc:  # noqa: BLE001
        logger.warning("[SecretInject] 后台读取平台 MCP %s 全局绑定失败: %s", server_id, exc)
        _flag_unresolved_references(resolved, denials)
        return resolved

    matched_slots: list[str] = []
    limit = await _max_inject_per_call()
    injected = 0
    for binding, secret_row in rows:
        if injected >= limit:
            break
        if binding.bound_by_user_id:
            continue
        slot = str(binding.slot or "")
        if (getattr(binding, "strategy", None) or "fixed") != "fixed":
            # 规则绑定要在「调用者是谁」的语境里求值，后台巡检没有操作者，只能跳过。
            # 故意不记 denial：同槽位常有一条固定头兜底，记拒会让整次探测失败。
            # 但必须留一条日志——否则远端 401 时看不出「规则绑定根本没被求值」。
            logger.info(
                "[SecretInject] 平台 MCP %s 的槽位 %s 是规则绑定，后台巡检无法求值，已跳过",
                server_id,
                slot or "<empty>",
            )
            continue
        if not slot.startswith("header:"):
            continue
        name = slot.partition(":")[2].strip()
        if not name:
            continue
        record = _to_record(secret_row)
        if not record.is_system:
            continue
        if str(record.id) not in granted_secret_ids:
            # 巡检没有操作者，「这条系统凭据有没有授权给调用者」无从判断；历史口径是
            # 不判授权直接注入。保持不变（存量平台服务的探测不会因为缺 grant 变红），
            # 但必须留痕：否则「一条谁都没被授权的凭据被后台解密外发」完全无声。
            logger.warning(
                "[SecretInject] 平台 MCP %s 的系统凭据 %s（槽位 %s）没有任何有效授权记录，"
                "巡检仍按历史口径注入；若确属无意，请在凭据中心补一条授权。",
                server_id,
                record.secret_key,
                slot,
            )
        matched_slots.append(slot)
        context = SecretContext(
            user_id="__system__",
            scene=SCENE_MCP,
            target_host=target,
            dept_code=None,
            allow_script_env=False,
            allow_external_host=platform_external,
        )
        denial = evaluate_secret(record, context, now=now)
        if denial:
            _record(denials, slot, denial, details=denial_details)
            continue
        ciphertext = SecretResolver._pick_ciphertext(secret_row, now)
        if not ciphertext:
            _record(denials, slot, "missing_binding", details=denial_details)
            continue
        plain = SecretResolver._decrypt(ciphertext)
        register_injected(plain)
        orig = _get_case_insensitive(resolved, name)
        rendered = _render_reference(
            orig,
            plain,
            secret_key=record.secret_key,
            slot=slot,
            denials=denials,
            value_path=getattr(binding, "value_path", "") or "",
            value_format=secret_row.value_format or "text",
        )
        if rendered is None:
            continue
        if name.lower() == "authorization":
            rendered = _keep_auth_scheme(rendered, orig)
        _set_case_insensitive(resolved, name, rendered)
        injected += 1

    if used is not None and matched_slots:
        used["user_id"] = "__system__"
        used["slots"] = sorted(set(matched_slots))

    _flag_unresolved_references(resolved, denials)
    return resolved


async def apply_mcp_bindings(
    server: Any,
    headers: dict[str, str],
    *,
    user_info: Mapping[str, Any] | None = None,
    denials: dict[str, str] | None = None,
    denial_details: dict[str, str] | None = None,
    used: dict[str, Any] | None = None,
    allow_system_global: bool = False,
) -> dict[str, str]:
    """把绑定的凭据填进 MCP 出站请求头。

    **绑定优先，且无条件覆盖。** MCP 的 ``fixed_token`` 和「其他 Header」的值都
    只是「没人绑时的默认值」：用户一旦显式绑定，就必须盖过它们，否则绑定永远
    不会生效。

    为什么不能沿用「只补空位」或「只认像凭据头的名字」的过滤：绑定是用户明确
    表达的意图，而配置里的旧值往往正是他要替换的东西。旧实现遇到「值非空 +
    名字不含 token/key/auth」的 Header 会直接跳过——连库都不查，使用记录里一条
    都没有，用户只看到「绑了但没生效」。更糟的是前端绑定后值输入框被隐藏，
    他没法自己把旧值清空，等于死锁。

    遍历的是**绑定槽位**而不是 headers：绑定表才是「谁要用凭据」的唯一事实
    来源，配置里有没有这个 Header 与此无关（没有就补上）；因此即使服务配置
    里的初始 headers 为空（``{}``），也要继续走绑定槽位检查。
    """
    # 局部兜底：调用方可以不传 denials（默认 None），但流水表要记的是**真实**
    # 拒因（structured_without_path / reference_field_missing …）。_record 在
    # denials 为 None 时什么都不写，最后 mark_usage_failed 就只能退回通用码
    # "reference_unresolved"，事后看不出到底配错了哪里。
    if denials is None:
        denials = {}
    user_id, dept_code = _current_user(user_info)
    user_attrs = _current_user_attrs(user_info)
    if not user_id:
        if allow_system_global:
            return await _apply_system_global_mcp_bindings(
                server,
                headers,
                denials=denials,
                denial_details=denial_details,
                used=used,
            )
        # 走到这儿说明既没有操作者、调用方也没要求解析系统级全局绑定（例如后台巡检
        # 撞上一个必须带用户断言的平台服务）：此时无法构造个人层语义，只能把占位符
        # 原样留下，由调用方按「凭据未解析」上报，而不是在这里静默当成已注入。
        _flag_unresolved_references(headers, denials)
        return headers

    # 「一条凭据供多个参数」时，同一份凭据在一次调用里只解密一次。
    # 作用域是这次调用：不进进程级缓存，改完凭据立刻生效，明文也不留在内存里。
    plain_cache: dict[str, str] = {}
    # 可见集合在同一层内对每个槽位都一样，查一次就够了。多值配法下「一条凭据
    # 供 5 个参数」原本要跑 5 次同样的权限过滤查询。
    visible_cache: dict[tuple[str, str], list] = {}
    server_id = str(getattr(server, "id", "") or "")
    if not server_id:
        _flag_unresolved_references(headers, denials)
        return headers

    slots = await list_bound_slots(
        CONSUMER_MCP, server_id, prefix="header:", user_id=user_id
    )
    if not slots:
        _flag_unresolved_references(headers, denials)
        return headers

    # 回传给调用方：这个服务对这个用户**有**绑定，出站连接就不能跨用户复用。
    # SSE 的 Header 在建连时冻结，共用会话等于把先建连那个人的凭据发给所有人。
    if used is not None:
        used["user_id"] = user_id
        used["slots"] = list(slots)

    target = host_of(getattr(server, "sse_url", None))
    trace_id = _current_trace_id()
    conversation_id = _current_conversation_id()
    resolved = dict(headers or {})
    limit = await _max_inject_per_call()
    injected = 0

    for slot in slots:
        if injected >= limit:
            logger.warning(
                "[SecretInject] MCP 服务 %s 命中注入上限 %s 条，其余槽位不再注入",
                getattr(server, "server_name", None) or server_id,
                limit,
            )
            break
        name = slot.partition(":")[2]
        if not name:
            continue
        try:
            result = await secret_resolver.resolve(
                user_id=user_id,
                scene=SCENE_MCP,
                consumer_type=CONSUMER_MCP,
                consumer_id=server_id,
                slot=slot,
                target_host=target,
                trace_id=trace_id,
                conversation_id=conversation_id,
                dept_code=dept_code,
                user_attrs=user_attrs,
                plain_cache=plain_cache,
                visible_cache=visible_cache,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SecretInject] MCP %s 的 %s 解析失败: %s", server_id, slot, exc)
            continue

        if result.ok and result.value is not None:
            plain = result.value.reveal()
            register_injected(plain)
            _original_header = _get_case_insensitive(resolved, name)
            rendered = _render_reference(
                # 槽位名与配置里的 Header 名大小写可能不一致；
                # 直接 get(name) 取不到时会误判成「没有引用」，把整段 JSON 盖上去。
                _original_header,
                plain,
                secret_key=result.secret_key,
                slot=slot,
                denials=denials,
                value_path=getattr(result, "value_path", ""),
                value_format=getattr(result, "value_format", ""),
            )
            if rendered is None:
                # 解密成功但渲染失败：这条流水已经记成 success 了，得改回来
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    (denials or {}).get(f"header:{name}") or "reference_unresolved",
                )
                continue
            if name.lower() == "authorization":
                # 固定 Token 那条路自动拼 Bearer，凭据这条路得补上同样的前缀，
                # 否则切过来之后凭据是裸 token，对方按 `Bearer` 解析直接 401
                rendered = _keep_auth_scheme(rendered, _original_header)
            _set_case_insensitive(resolved, name, rendered)
            injected += 1
        else:
            _record(
                denials, slot, result.denial,
                detail=getattr(result, "detail", "") or "",
                details=denial_details,
            )

    _flag_unresolved_references(resolved, denials)
    return resolved


def mcp_arg_slots(tool_record: Any) -> list[tuple[str, str]]:
    """工具声明过的凭据参数 → ``[(参数名, 槽位), ...]``。

    槽位是 ``arg:<短工具名>:<参数名>``。带工具名是因为同一服务下多个工具可能都有
    ``api_key``，光靠参数名会互相覆盖；用 ``:`` 后的短名即可，服务已经由
    ``consumer_id`` 限定。
    """
    import json as _json

    raw = getattr(tool_record, "credential_params", None)
    if not raw:
        return []
    try:
        names = _json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        # 字段写坏了按「没有声明」处理：宁可什么都不注入，也不能拿半截数据去猜
        logger.warning(
            "[SecretInject] 工具 %s 的 credential_params 不是合法 JSON，跳过",
            getattr(tool_record, "tool_name", "?"),
        )
        return []
    if not isinstance(names, list):
        return []

    full_name = str(getattr(tool_record, "tool_name", "") or "")
    short = full_name.split(":", 1)[1] if ":" in full_name else full_name
    if not short:
        return []
    return [
        (name, f"arg:{short}:{name}")
        for name in names
        if isinstance(name, str) and name.strip()
    ]


async def _mcp_server_host(server_id: str) -> str | None:
    """按 server_id 回查 MCP 服务的出站目标域名。

    Header 那条链路的调用方手里就有 ``server`` 对象，直接 ``host_of(sse_url)``
    就够了。参数级注入只拿得到 ``tool_record``，只能回查一次。

    **这一步不能省**：``host_allowed`` 在目标域名为空时**先**返回 ``False``，
    连白名单里的 ``*`` 都走不到。少传 host 的表现就是「明明设了 ``*``，还是
    denied_by_host」，而凭据页面上看不出任何问题。
    """
    from app.core.orm import AsyncSessionLocal
    from app.models.mcp import McpServer

    try:
        async with AsyncSessionLocal() as session:
            server = await session.get(McpServer, server_id)
    except Exception:  # noqa: BLE001 - 查不到就让白名单按「无目标域名」判定
        logger.warning(
            "[SecretInject] 读取 MCP 服务 %s 的地址失败，域名白名单按无目标域名处理",
            server_id,
            exc_info=True,
        )
        return None
    return host_of(getattr(server, "sse_url", None))


async def _resolve_choices(
    choices: Mapping[str, str],
    *,
    user_id: str,
    dept_code: str | None,
) -> dict[str, str]:
    """把模型填的 ``c3`` 换成 secret_id。

    重建候选用的是**和 ``list_my_credentials`` 完全相同的排序**（secret_key → id），
    所以模型看到第 3 条、回传 ``c3``，这里取到的就是同一条。

    任何一步不成立都返回空 dict（= 当成模型没选）：编号越界、查库失败、凭据已失效。
    **绝不猜**——猜错会把值注入到错误的凭据上。
    """
    from app.core.orm import AsyncSessionLocal
    from app.services.secrets.center import list_visible_secrets
    from app.services.secrets.locator import catalog_sort_key, parse_choice

    indexes = {name: parse_choice(text) for name, text in choices.items()}
    if not any(indexes.values()):
        # 模型给了编号但一个都解析不出来（比如写成「第 3 条」而不是 c3）。
        # 以前这里静默返回，事后无法回答「模型到底有没有挑」。
        logger.info(
            "[SecretCatalog] 模型填的凭据编号无法解析，按未选择处理: %s",
            {name: str(text) for name, text in choices.items()},
        )
        return {}

    try:
        async with AsyncSessionLocal() as session:
            rows = await list_visible_secrets(
                session, user_id=user_id, dept_code=dept_code, only_active=True
            )
    except Exception as exc:  # noqa: BLE001 - 拿不到候选就退回「模型没选」
        logger.warning("[SecretInject] 解析凭据编号时读取可见凭据失败: %s", exc)
        return {}

    ordered = sorted(rows, key=catalog_sort_key)
    resolved: dict[str, str] = {}
    for name, index in indexes.items():
        if index and index <= len(ordered):
            secret_id = str(getattr(ordered[index - 1], "id", "") or "")
            if secret_id:
                resolved[name] = secret_id
        elif index:
            # 越界：编号指向你根本看不到的那一条。必须留痕——用户看到的是
            # 「规则未命中」，而真正的原因可能是模型记错了清单长度。
            logger.info(
                "[SecretCatalog] 模型编号越界，按未选择处理: 参数=%s 编号=c%s 可见=%s 条",
                name,
                index,
                len(ordered),
            )
    return resolved


async def apply_mcp_arg_bindings(
    tool_record: Any,
    arguments: dict[str, Any],
    *,
    user_info: Mapping[str, Any] | None = None,
    denials: dict[str, str] | None = None,
    denial_details: dict[str, str] | None = None,
) -> dict[str, Any]:
    """把凭据填进 MCP 工具调用的 ``arguments``。

    只处理工具上**声明过**的 ``credential_params``——声明过的参数已经不在模型
    可见的 schema 里，模型不会给值，这里填的就是唯一来源。没声明的参数原样透传。

    与 Header 那条链路的区别：Header 是「没人绑时的默认值」，所以绑定优先覆盖；
    这里没有「默认值」可言（模型看不到它），取不到就是取不到，由调用方报错。
    """
    # 局部兜底：调用方可以不传 denials（默认 None），但流水表要记的是**真实**
    # 拒因（structured_without_path / reference_field_missing …）。_record 在
    # denials 为 None 时什么都不写，最后 mark_usage_failed 就只能退回通用码
    # "reference_unresolved"，事后看不出到底配错了哪里。
    if denials is None:
        denials = {}
    pairs = mcp_arg_slots(tool_record)
    if not pairs:
        return arguments

    # 参数声明的类型：配置期已经允许数字/布尔参数绑凭据，注入时得按它转一次类型。
    # 解析失败按「没声明」处理，保持旧行为而不是让整个注入挂掉。
    param_specs: dict[str, Any] = {}
    try:
        schema = _json_loads(getattr(tool_record, "parameter_schema", "") or "{}")
    except ValueError:
        schema = {}
    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
        param_specs = schema["properties"]


    # 「一条凭据供多个参数」时，同一份凭据在一次调用里只解密一次。
    # 作用域是这次调用：不进进程级缓存，改完凭据立刻生效，明文也不留在内存里。
    plain_cache: dict[str, str] = {}
    # 可见集合在同一层内对每个槽位都一样，查一次就够了。多值配法下「一条凭据
    # 供 5 个参数」原本要跑 5 次同样的权限过滤查询。
    visible_cache: dict[tuple[str, str], list] = {}
    user_id, dept_code = _current_user(user_info)
    user_attrs = _current_user_attrs(user_info)
    if not user_id:
        return arguments

    server_id = str(getattr(tool_record, "server_id", "") or "")
    if not server_id:
        return arguments

    target = await _mcp_server_host(server_id)
    trace_id = _current_trace_id()
    conversation_id = _current_conversation_id()
    resolved = dict(arguments)
    limit = await _max_inject_per_call()

    # 模型可能通过编号字段指定用哪条；只有规则未命中且开了 on_miss=model 时
    # 解析层才会采纳它，规则命中时会被忽略（并记「判断不一致」日志）。
    from app.services.secrets.locator import choice_field

    choices = {
        name: str(arguments.get(choice_field(name)) or "").strip()
        for name, _slot in pairs
        if str(arguments.get(choice_field(name)) or "").strip()
    }
    preferred = (
        await _resolve_choices(choices, user_id=user_id, dept_code=dept_code)
        if choices
        else {}
    )

    for index, (name, slot) in enumerate(pairs):
        if index >= limit:
            logger.warning(
                "[SecretInject] 工具 %s 声明了 %s 个凭据参数，超过单次注入上限 %s，其余不再注入",
                getattr(tool_record, "tool_name", "?"), len(pairs), limit,
            )
            break
        try:
            result = await secret_resolver.resolve(
                user_id=user_id,
                scene=SCENE_MCP,
                consumer_type=CONSUMER_MCP,
                consumer_id=server_id,
                slot=slot,
                target_host=target,
                trace_id=trace_id,
                conversation_id=conversation_id,
                dept_code=dept_code,
                # 参数级注入：模型填的其余参数就是规则的匹配来源。
                # 去掉凭据参数自身——用一条凭据决定另一条会形成依赖环。
                rule_args={k: v for k, v in arguments.items() if k != name},
                user_attrs=user_attrs,
                preferred_secret_id=preferred.get(name),
                plain_cache=plain_cache,
                visible_cache=visible_cache,
            )
        except Exception as exc:  # noqa: BLE001 - 凭据中心挂了不该炸掉工具调用
            logger.warning(
                "[SecretInject] 工具 %s 的参数 %s 解析失败: %s",
                getattr(tool_record, "tool_name", "?"), name, exc,
            )
            if denials is not None:
                denials[slot] = None
            continue

        if result.ok and result.value is not None:
            # 无条件覆盖：模型理论上不会给这个参数值（schema 里已剔除），
            # 但如果它从上下文里猜出来传了，凭据才是唯一可信来源。
            plain = result.value.reveal()
            register_injected(plain)
            picked = _apply_value_path(
                plain,
                getattr(result, "value_path", ""),
                slot=slot,
                denials=denials,
                value_format=getattr(result, "value_format", ""),
                # 参数值要交给对方的 schema 校验，数字/布尔/数组都得是原类型
                typed=True,
            )
            if picked is _MISSING:
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    (denials or {}).get(slot) or "reference_unresolved",
                )
                continue
            # 凭据里的字段可能存成 "465"，而远端声明的是 integer。配置期放开了这类
            # 参数，运行期不转就是让远端回一句「类型不符」，用户查不到凭据这边来。
            declared = declared_param_type(param_specs.get(name))
            coerced, coerce_error = coerce_to_declared_type(picked, declared)
            if coerce_error:
                logger.warning(
                    "[SecretInject] 工具 %s 的参数 %s 类型不符：槽位 %s 的值转不成 %s",
                    getattr(tool_record, "tool_name", "?"), name, slot, declared,
                )
                # 直接存 code，不走 _record：那是 header 侧的助手，会跳过「没绑定」，
                # 而参数级里没有值就是缺参数，任何原因都得报出来。
                denials[slot] = coerce_error
                # detail 是给调用方拼错误信息用的（比如「要找 mail.a@b.com」）。
                # 这里同样绕开 _record，所以得自己记一份。
                if denial_details is not None:
                    detail = getattr(result, "detail", "") or ""
                    if detail:
                        denial_details[slot] = detail
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None), coerce_error
                )
                continue
            resolved[name] = coerced
        else:
            # **不能复用 `_record`**：它特意跳过「没有绑定」，因为对 Header 而言
            # 那是常态。参数级正相反——声明过就必须有值，没绑同样是缺参数。
            if denials is not None:
                denials[slot] = result.denial
            # 同上：绕开 _record 就得自己记 detail，否则调用方只能报一个 code
            if denial_details is not None:
                detail = getattr(result, "detail", "") or ""
                if detail:
                    denial_details[slot] = detail

    return resolved


def shell_quote(value: str) -> str:
    """把一个值渲染成 POSIX shell 单引号字面量。

    **这不是洁癖，是防注入**。脚本环境变量文件是用 ``. file`` 加载的，而 ``.`` 会
    执行命令替换——凭据值里只要出现 ``$(...)`` 或反引号，就等于让提交凭据的人
    在别人的脚本里执行任意命令。单引号包起来之后 ``$`` 和反引号都不展开，只有
    单引号本身需要特殊处理（``'\''``：结束、转义一个、重开）。
    """
    return "'" + str(value).replace("'", "'\\''") + "'"


def build_env_file_content(env: Mapping[str, str]) -> str:
    """把环境变量渲染成可被 ``. file`` 安全加载的内容。"""
    return "\n".join(f"{name}={shell_quote(value)}" for name, value in env.items()) + "\n"


#: 查绑定失败后的熔断截止时刻。
#:
#: 表不存在（迁移没执行）时每次调用都会抛一次异常。没有熔断的话，脚本工具每跑
#: 一次就刷一条 WARNING、多一次必然失败的查询——日志被淹没之后，真正的故障反而
#: 看不见了。
_bindings_unavailable_until = 0.0
_BINDINGS_COOLDOWN_SECONDS = 60.0


async def list_bound_slots(
    consumer_type: str,
    consumer_id: str,
    *,
    prefix: str,
    user_id: str,
) -> list[str]:
    """列出某个消费者上「属于我」的绑定槽位。

    ``sys_secret_bindings`` 里既有管理员做的全局绑定（``bound_by_user_id IS NULL``）,
    也有别人做的个人绑定。后者必须排除——A 把凭据绑到共享脚本上，B 不该跟着用。
    """
    from sqlalchemy import select

    from app.core.orm import AsyncSessionLocal
    from app.models.secret import SecretBinding

    global _bindings_unavailable_until

    if not consumer_type or not consumer_id:
        return []
    if time.monotonic() < _bindings_unavailable_until:
        return []
    try:
        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(SecretBinding).where(
                        SecretBinding.consumer_type == consumer_type,
                        SecretBinding.consumer_id == consumer_id,
                    )
                )
            ).scalars().all()
    except Exception:  # noqa: BLE001 - 表不存在/库抖动一律按「没有绑定」
        _bindings_unavailable_until = time.monotonic() + _BINDINGS_COOLDOWN_SECONDS
        logger.warning(
            "[SecretInject] 读取绑定失败，%d 秒内不再重试（凭据注入暂停）: %s/%s",
            int(_BINDINGS_COOLDOWN_SECONDS),
            consumer_type,
            consumer_id,
            exc_info=True,
        )
        return []

    slots: list[str] = []
    for row in rows:
        # 空串与 NULL 都表示全局绑定
        if row.bound_by_user_id and row.bound_by_user_id != user_id:
            continue
        if not str(row.slot or "").startswith(prefix):
            continue
        slots.append(row.slot)
    return sorted(set(slots))


async def apply_script_env_bindings(
    tool_config: Any,
    *,
    user_info: Mapping[str, Any] | None = None,
    denials: dict[str, str] | None = None,
    denial_details: dict[str, str] | None = None,
) -> dict[str, str]:
    """解析脚本工具要注入的环境变量，返回 ``{变量名: 值}``。

    **默认拿不到任何东西**：``SCENE_SCRIPT_ENV`` 要求平台策略
    (``secret_policy_allow_script_env``) 与用户偏好 (``sys_secret_user_prefs``)
    同时为真，两层默认都是关。闸门在 ``resolver.evaluate_secret`` 里，不在这里——
    这样「开关在哪、谁拦的」只有一个答案。

    值会写进会话工作区里的一个 0600 文件再由 shell ``.`` 加载，**不进命令行**：
    ``ps aux`` 和容器进程列表都看得到命令行，看得见就等于泄露。
    """
    # 局部兜底：调用方可以不传 denials（默认 None），但流水表要记的是**真实**
    # 拒因（structured_without_path / reference_field_missing …）。_record 在
    # denials 为 None 时什么都不写，最后 mark_usage_failed 就只能退回通用码
    # "reference_unresolved"，事后看不出到底配错了哪里。
    if denials is None:
        denials = {}
    from app.services.secrets.policy import CONSUMER_SCRIPT, SCENE_SCRIPT_ENV

    # 「一条凭据供多个参数」时，同一份凭据在一次调用里只解密一次。
    # 作用域是这次调用：不进进程级缓存，改完凭据立刻生效，明文也不留在内存里。
    plain_cache: dict[str, str] = {}
    # 可见集合在同一层内对每个槽位都一样，查一次就够了。多值配法下「一条凭据
    # 供 5 个参数」原本要跑 5 次同样的权限过滤查询。
    visible_cache: dict[tuple[str, str], list] = {}
    user_id, dept_code = _current_user(user_info)
    user_attrs = _current_user_attrs(user_info)
    if not user_id:
        return {}

    tool_id = str(getattr(tool_config, "id", "") or "")
    if not tool_id:
        return {}

    slots = await list_bound_slots(
        CONSUMER_SCRIPT, tool_id, prefix="env:", user_id=user_id
    )
    if not slots:
        return {}

    trace_id = _current_trace_id()

    conversation_id = _current_conversation_id()
    resolved: dict[str, str] = {}
    limit = await _max_inject_per_call()
    if len(slots) > limit:
        logger.warning(
            "[SecretInject] 脚本 %s 绑了 %s 个环境变量，超过单次注入上限 %s，只注入前 %s 个",
            tool_id,
            len(slots),
            limit,
            limit,
        )
        slots = slots[:limit]

    for slot in slots:
        name = slot.partition(":")[2]
        if not name:
            continue
        try:
            result = await secret_resolver.resolve(
                user_id=user_id,
                scene=SCENE_SCRIPT_ENV,
                consumer_type=CONSUMER_SCRIPT,
                consumer_id=tool_id,
                slot=slot,
                trace_id=trace_id,
                conversation_id=conversation_id,
                dept_code=dept_code,
                user_attrs=user_attrs,
                plain_cache=plain_cache,
                visible_cache=visible_cache,
            )
        except Exception:  # noqa: BLE001
            logger.warning("[SecretInject] 脚本 %s 的 %s 解析失败", tool_id, slot, exc_info=True)
            continue
        if result.ok and result.value is not None:
            plain = result.value.reveal()
            register_injected(plain)
            picked = _apply_value_path(
                plain,
                getattr(result, "value_path", ""),
                slot=slot,
                denials=denials,
                value_format=getattr(result, "value_format", ""),
                # 环境变量只能放字符串：os.environ 不接受数字/布尔
            )
            if picked is _MISSING:
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    (denials or {}).get(slot) or "reference_unresolved",
                )
                continue
            resolved[name] = picked
        else:
            _record(
                denials, slot, result.denial,
                detail=getattr(result, "detail", "") or "",
                details=denial_details,
            )
    return resolved


_SKILL_STRATEGY_RANK = {"fixed": 0, "context": 1, "rule": 2}


async def _list_effective_skill_bindings(
    consumer_id: str, *, user_id: str
) -> list[tuple[str, str, str]]:
    """列出指定 Skill 对当前用户实际生效的槽位策略，返回 ``[(slot, strategy, value_path)]``。

    同槽位个人覆盖层（``bound_by_user_id == user_id``）优先于平台全局默认层（``""``/``NULL``）；
    同层若残留多条不同策略脏数据，统一按 ``rule > context > fixed`` 稳定取优；
    查表失败时复用 ``_bindings_unavailable_until`` 60 秒冷却熔断，避免刷屏日志。
    """
    from sqlalchemy import or_, select
    from app.core.orm import AsyncSessionLocal
    from app.models.secret import SecretBinding
    from app.services.secrets.policy import CONSUMER_SKILL

    global _bindings_unavailable_until

    if not consumer_id or not user_id:
        return []
    if time.monotonic() < _bindings_unavailable_until:
        return []

    is_personal_skill = consumer_id.startswith("personal:")
    owner_cond = (
        SecretBinding.bound_by_user_id == str(user_id)
        if is_personal_skill
        else or_(
            SecretBinding.bound_by_user_id.is_(None),
            SecretBinding.bound_by_user_id == "",
            SecretBinding.bound_by_user_id == str(user_id),
        )
    )
    try:
        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(
                        SecretBinding.slot,
                        SecretBinding.strategy,
                        SecretBinding.value_path,
                        SecretBinding.bound_by_user_id,
                    ).where(
                        SecretBinding.consumer_type == CONSUMER_SKILL,
                        SecretBinding.consumer_id == consumer_id,
                        owner_cond,
                    )
                )
            ).all()
    except Exception:  # noqa: BLE001 - 表不存在/库抖动一律熔断冷却，按无绑定处理
        _bindings_unavailable_until = time.monotonic() + _BINDINGS_COOLDOWN_SECONDS
        logger.warning(
            "[SecretInject] 读取 Skill 环境变量绑定失败，%d 秒内不再重试: %s",
            int(_BINDINGS_COOLDOWN_SECONDS),
            consumer_id,
            exc_info=True,
        )
        return []

    # (strategy, value_path, is_personal, rank)
    by_slot: dict[str, tuple[str, str, bool, int]] = {}
    for slot, strategy, value_path, owner in rows:
        slot_str = str(slot or "")
        if not slot_str.startswith("env:"):
            continue
        is_personal = bool(owner)
        strat = str(strategy or "fixed").strip().lower()
        vpath = str(value_path or "").strip()
        rank = _SKILL_STRATEGY_RANK.get(strat, 0)
        prev = by_slot.get(slot_str)
        if prev is None:
            by_slot[slot_str] = (strat, vpath, is_personal, rank)
        elif is_personal and not prev[2]:
            by_slot[slot_str] = (strat, vpath, is_personal, rank)
        elif is_personal == prev[2] and rank > prev[3]:
            by_slot[slot_str] = (strat, vpath, is_personal, rank)

    return [(slot, info[0], info[1]) for slot, info in sorted(by_slot.items())]


async def resolve_skill_env(
    *,
    scope: str,
    skill_id: str,
    user_info: Any,
    denials: dict[str, str] | None = None,
    denial_details: dict[str, str] | None = None,
    conversation_id: str | None = None,
    redact_values_out: list[str] | None = None,
) -> dict[str, str]:
    """解析指定 Skill 要注入给单次 Bash 子进程的环境变量，返回 ``{变量名: 值}``。

    支持三种生效策略：
    - ``fixed``（固定凭据，含单值与结构化 JSON 取字段）；
    - ``rule``（按用户身份规则动态定位凭据，经 ``secret_resolver.resolve`` 走全套闸门）；
    - ``context``（用户上下文属性如 ``{user.email}`` / ``{user.dept_code}``，直接展开注入且不误脱敏）。

    仅对 ``credential``（密钥类）登记实时脱敏，``variable`` 与 ``context`` 不误打码。
    """
    if denials is None:
        denials = {}

    from app.services.ai.tools.user_placeholders import (
        current_user_variables,
        parse_single_user_placeholder,
        resolve_user_variables,
    )
    from app.services.secrets.policy import CONSUMER_SKILL, SCENE_SCRIPT_ENV, TYPE_VARIABLE
    from app.services.skill_env_binding_service import (
        FORBIDDEN_BIND_ENV_VARS,
        skill_consumer_id,
    )

    user_id, dept_code = _current_user(user_info)
    user_attrs = _current_user_attrs(user_info)
    if not user_id or not skill_id:
        return {}

    cid = skill_consumer_id(scope, skill_id)
    effective_slots = await _list_effective_skill_bindings(cid, user_id=user_id)
    if not effective_slots:
        return {}

    resolved: dict[str, str] = {}
    context_slots = [entry for entry in effective_slots if entry[1] == "context"]
    secret_slots = [entry for entry in effective_slots if entry[1] != "context"]

    # 1. 解析上下文属性（非敏感用户身份维度，不涉凭据解密、不占凭据注入上限、不进脱敏集合）
    if context_slots:
        ctx_vars = resolve_user_variables(user_info)
        # 若未跨用户，补齐 AgentContext.user_dimensions 中可能已展平的 extra_data 维度
        fallback_vars = current_user_variables()
        if fallback_vars:
            fb_uid = fallback_vars.get("user_id") or fallback_vars.get("id")
            if fb_uid is None or str(fb_uid) == str(user_id):
                for k, v in fallback_vars.items():
                    if k not in ctx_vars and v not in (None, ""):
                        ctx_vars[k] = v
        # 兼容历史 user_info 用 username 而非 user_name 的链路，与 _current_user_attrs 同口径
        if "user_name" not in ctx_vars and user_attrs.get("user_name"):
            ctx_vars["user_name"] = user_attrs["user_name"]

        for slot, _strat, expr in context_slots:
            name = slot.partition(":")[2]
            if not name or name.upper() in FORBIDDEN_BIND_ENV_VARS:
                continue
            attr_key = parse_single_user_placeholder(expr)
            if not attr_key:
                continue
            val = ctx_vars.get(attr_key)
            if val is None or val == "":
                logger.info(
                    "[SecretInject] 技能 %s 的上下文属性环境变量 %s（%s）当前用户无值，跳过注入",
                    cid,
                    name,
                    expr,
                )
                continue
            if isinstance(val, (dict, list)):
                import json as _json

                resolved[name] = _json.dumps(val, ensure_ascii=False)
            else:
                resolved[name] = str(val)

    # 2. 解析固定凭据（fixed）与按身份规则匹配（rule）
    if not secret_slots:
        return resolved

    plain_cache: dict[str, str] = {}
    visible_cache: dict[tuple[str, str], list] = {}
    trace_id = _current_trace_id()
    conv_id = str(conversation_id or "").strip() or _current_conversation_id()

    limit = await _max_inject_per_call()
    # 限流按「去重后实际取用的不同凭据条数」统计：同一条结构化多值凭据展开出多个环境变量
    # （例如 SMTP 的 5 个字段）共享 1 条凭据配额，避免默认 limit=3 时截断第 4/5 个字段。
    distinct_secret_ids: set[str] = set()

    for slot, _strat, _vpath in secret_slots:
        name = slot.partition(":")[2]
        if not name or name.upper() in FORBIDDEN_BIND_ENV_VARS:
            continue
        try:
            result = await secret_resolver.resolve(
                user_id=user_id,
                scene=SCENE_SCRIPT_ENV,
                consumer_type=CONSUMER_SKILL,
                consumer_id=cid,
                slot=slot,
                trace_id=trace_id,
                conversation_id=conv_id,
                dept_code=dept_code,
                user_attrs=user_attrs,
                plain_cache=plain_cache,
                visible_cache=visible_cache,
            )
        except Exception:  # noqa: BLE001
            logger.warning("[SecretInject] 技能 %s 的 %s 解析失败", cid, slot, exc_info=True)
            continue
        if result.ok and result.value is not None:
            resolved_secret_id = str(getattr(result, "secret_id", "") or "") or slot
            if resolved_secret_id not in distinct_secret_ids and len(distinct_secret_ids) >= limit:
                logger.warning(
                    "[SecretInject] 技能 %s 注入凭据条数超过单次上限 %s，跳过 %s",
                    cid,
                    limit,
                    slot,
                )
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    "max_inject_exceeded",
                )
                _record(
                    denials,
                    slot,
                    "max_inject_exceeded",
                    detail=f"单次最多注入 {limit} 条不同凭据",
                    details=denial_details,
                )
                continue
            plain = result.value.reveal()
            should_redact = getattr(result, "secret_type", "credential") != TYPE_VARIABLE
            picked = _apply_value_path(
                plain,
                getattr(result, "value_path", ""),
                slot=slot,
                denials=denials,
                value_format=getattr(result, "value_format", ""),
                register=False,
            )
            if picked is _MISSING:
                await secret_resolver.mark_usage_failed(
                    getattr(result, "usage_id", None),
                    (denials or {}).get(slot) or "reference_unresolved",
                )
                continue
            distinct_secret_ids.add(resolved_secret_id)
            if should_redact and picked:
                if redact_values_out is not None:
                    redact_values_out.append(picked)
                else:
                    register_injected(picked)
            resolved[name] = picked
        else:
            _record(
                denials,
                slot,
                result.denial,
                detail=getattr(result, "detail", "") or "",
                details=denial_details,
            )
    return resolved
