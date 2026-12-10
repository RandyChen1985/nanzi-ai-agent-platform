"""API 工具参数里的用户变量占位符。

工具参数（尤其是「默认值」）经常需要按调用者取值：把 ``order_id`` 默认成当前
用户 ID、把申请人写成当前用户姓名。元数据行级权限已经支持 ``{user.user_name}``
这类占位符，这里复用同一套变量口径，避免两处各定义一套字段名。

变量来源优先级：

1. ``AgentContext.user_dimensions``——已由上下文管理器把 ``extra_data`` 展平，
   委派子智能体共享同一份维度；
2. ``current_user_info``——普通会话请求开始时写入的原始 user_info。

只暴露白名单内的安全字段；``extra_data`` 中的敏感键（password / token /
api_key 等）一律不参与替换，避免有人用 ``{user.password}`` 把凭据发给外部接口。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Mapping

logger = logging.getLogger(__name__)

USER_PLACEHOLDER_RE = re.compile(r"\{user\.([A-Za-z_][A-Za-z0-9_]*)\}")

#: 与元数据管理、SQL 行级权限保持一致的内置用户属性（``id`` 另以 ``user_id`` 别名提供）。
CORE_USER_VARIABLE_KEYS = (
    "id",
    "user_id",
    "user_name",
    "real_name",
    "email",
    "dept_code",
    "org_path",
    "role",
)

SINGLE_USER_PLACEHOLDER_RE = re.compile(r"^\{user\.([A-Za-z_][A-Za-z0-9_]*)\}$")


def parse_single_user_placeholder(expr: Any) -> str | None:
    """解析单一用户上下文属性占位符（``{user.xxx}``）并返回字段名。

    - 仅接受整串就是一个 ``{user.<key>}`` 的写法（前后允许空白，由调用方规范化）；
    - 自动拒绝敏感键（如 ``password`` / ``token`` / ``secret``），防止把敏感扩展字段
      配置成上下文注入参数。
    """
    if not isinstance(expr, str):
        return None
    match = SINGLE_USER_PLACEHOLDER_RE.fullmatch(expr.strip())
    if not match:
        return None
    key = match.group(1)
    from app.services.ai.user_extra_data import is_sensitive_key

    if is_sensitive_key(key):
        return None
    return key


class UserPlaceholderError(ValueError):
    """占位符存在，但当前请求取不到对应的用户变量。"""

    def __init__(self, placeholders: list[str]):
        self.placeholders = placeholders
        names = "、".join(f"{{user.{name}}}" for name in placeholders)
        super().__init__(
            f"用户变量 {names} 没有取到值：请确认当前用户已配置该字段，"
            "或修正工具参数里的占位符"
        )


def contains_user_placeholder(value: Any) -> bool:
    """值里是否出现 ``{user.xxx}``（对象/数组默认值也会递归检查）。"""
    if isinstance(value, str):
        return bool(USER_PLACEHOLDER_RE.search(value))
    if isinstance(value, Mapping):
        return any(contains_user_placeholder(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(contains_user_placeholder(item) for item in value)
    return False


def _coerce_user_id(raw: Any) -> Any:
    """用户主键统一成整数，方便 integer 类型参数直接落位。"""
    if isinstance(raw, bool):
        return raw
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return raw


def _load_extra_data(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _is_empty_variable_value(value: Any) -> bool:
    """None、空串或纯空白串一律视为未配置（保留 0 / False 等有效非空标量）。"""
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _variables_from_extra_data(
    raw: Any,
    variables: dict[str, Any],
) -> None:
    from app.services.ai.user_extra_data import is_sensitive_key

    for key, value in _load_extra_data(raw).items():
        key_text = str(key)
        if key_text in CORE_USER_VARIABLE_KEYS or key_text in variables:
            continue
        if is_sensitive_key(key_text) or _is_empty_variable_value(value):
            continue
        variables[key_text] = value


def resolve_user_variables(user_info: Mapping[str, Any] | None) -> dict[str, Any]:
    """把原始 user_info 归一成 ``{变量名: 值}``。

    刻意只读取白名单核心字段与 ``extra_data``，绝不遍历 ``user_info`` 顶层全部键，
    防止认证/会话元数据（如 ``session_id`` / ``auth_type`` / ``ip``）意外暴露为
    ``{user.xxx}`` 变量。
    """
    info = dict(user_info or {})
    raw_uid = info.get("user_id")
    if raw_uid is None:
        raw_uid = info.get("id")

    variables: dict[str, Any] = {}
    if not _is_empty_variable_value(raw_uid):
        variables["id"] = _coerce_user_id(raw_uid)
        variables["user_id"] = variables["id"]
    for key in ("user_name", "real_name", "email", "dept_code", "org_path", "role"):
        value = info.get(key)
        if not _is_empty_variable_value(value):
            variables[key] = value
    _variables_from_extra_data(info.get("extra_data"), variables)
    return variables


def _variables_from_dimensions(dimensions: Mapping[str, Any]) -> dict[str, Any]:
    """``AgentContext.user_dimensions`` 已展平 extra_data，这里只做白名单过滤。"""
    from app.services.ai.user_extra_data import is_sensitive_key

    variables: dict[str, Any] = {}
    for key in CORE_USER_VARIABLE_KEYS:
        value = dimensions.get(key)
        if key == "user_id" and value is None:
            value = dimensions.get("id")
        if _is_empty_variable_value(value):
            continue
        variables[key] = _coerce_user_id(value) if key in {"id", "user_id"} else value
    _variables_from_extra_data(dimensions.get("extra_data"), variables)
    for key, value in dimensions.items():
        key_text = str(key)
        if key_text in CORE_USER_VARIABLE_KEYS or key_text in variables or key_text == "extra_data":
            continue
        if is_sensitive_key(key_text) or _is_empty_variable_value(value):
            continue
        variables[key_text] = value
    return variables


def current_user_variables() -> dict[str, Any]:
    """读取当前请求的用户变量。

    与凭据注入层的 ``_context_user_identity`` 保持同口径合并策略：
    优先 ``AgentContext.user_dimensions``，若同用户（或未带 id）在
    ``current_user_info`` 中还有额外字段（如 ``email``），则补齐缺失字段；
    若两者 ``id`` 不同（跨用户委派/后台任务），严格隔离绝不混用。
    """
    dim_vars: dict[str, Any] = {}
    try:
        from app.core.context import get_current_agent_context

        agent_context = get_current_agent_context()
        dimensions = getattr(agent_context, "user_dimensions", None) if agent_context else None
        if dimensions:
            dim_vars = _variables_from_dimensions(dimensions)
    except Exception:
        logger.debug("读取 AgentContext 用户维度失败", exc_info=True)

    info_vars: dict[str, Any] = {}
    try:
        from app.utils.context import current_user_info

        info_vars = resolve_user_variables(current_user_info.get())
    except Exception:
        logger.debug("读取 current_user_info 失败", exc_info=True)

    if not dim_vars:
        return info_vars
    if not info_vars:
        return dim_vars

    dim_uid = dim_vars.get("id")
    info_uid = info_vars.get("id")
    if dim_uid is not None and info_uid is not None and str(dim_uid) != str(info_uid):
        return dim_vars
    return {**info_vars, **dim_vars}


def effective_user_variables(
    user_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """合并「显式传入的 user_info」与「当前请求上下文」的用户变量表。

    MCP 工具参数注入与服务出站 Header 注入共用这一份口径：

    - 两者是同一用户（或有一方未带 id）时用上下文兜底缺失字段——常见于
      ``AgentContext`` 只有 ``user_id``、email/部门在 ``current_user_info`` 里；
    - ``id`` 不同（跨用户委派、后台任务）时严格用显式那份，绝不混用，
      否则会把 A 用户的部门/邮箱以 B 的身份发出去。
    """
    ctx_variables = current_user_variables()
    if not user_info:
        return ctx_variables

    explicit_variables = resolve_user_variables(user_info)
    explicit_uid = explicit_variables.get("id")
    ctx_uid = ctx_variables.get("id")
    if (
        explicit_uid is not None
        and ctx_uid is not None
        and str(explicit_uid) != str(ctx_uid)
    ):
        return explicit_variables
    return {**ctx_variables, **explicit_variables}


def _placeholder_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _coerce_placeholder_value(value: Any, expected_type: str | None) -> Any:
    """整串就是一个占位符时保留变量本身的类型，避免 integer 被发成字符串。"""
    if expected_type == "string":
        return _placeholder_text(value)
    if expected_type in {"integer", "number"}:
        try:
            return int(str(value).strip()) if expected_type == "integer" else float(value)
        except (TypeError, ValueError):
            return value
    if expected_type == "boolean":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"true", "1", "yes", "on"}:
            return True
        if text in {"false", "0", "no", "off"}:
            return False
        return value
    return value


def replace_user_placeholders(
    value: Any,
    variables: Mapping[str, Any],
    *,
    expected_type: str | None = None,
) -> Any:
    """递归替换值里的 ``{user.xxx}``。

    - 整个值就是一个占位符时，按 ``expected_type`` 保留原始类型；
    - 占位符嵌在文本里时按字符串插值（如 ``Bearer {user.user_name}``）；
    - 任一变量取不到就抛 :class:`UserPlaceholderError`——宁可让本次调用
      明确失败，也不要把空字符串发给外部接口（空过滤条件可能反而放宽范围）。
    """
    if isinstance(value, str):
        matches = list(USER_PLACEHOLDER_RE.finditer(value))
        if not matches:
            return value

        missing = [
            match.group(1)
            for match in matches
            if match.group(1) not in variables
        ]
        if missing:
            raise UserPlaceholderError(list(dict.fromkeys(missing)))

        if len(matches) == 1 and matches[0].span() == (0, len(value)):
            return _coerce_placeholder_value(
                variables[matches[0].group(1)],
                expected_type,
            )

        return USER_PLACEHOLDER_RE.sub(
            lambda match: _placeholder_text(variables[match.group(1)]),
            value,
        )

    if isinstance(value, Mapping):
        return {
            key: replace_user_placeholders(item, variables)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [replace_user_placeholders(item, variables) for item in value]

    return value


def replace_headers_user_placeholders(
    headers: Mapping[str, Any],
    variables: Mapping[str, Any],
) -> dict[str, Any]:
    """Headers 里的用户变量也替换（常见于 ``X-User: {user.user_name}``）。"""
    return {
        str(key): replace_user_placeholders(value, variables)
        for key, value in headers.items()
    }
