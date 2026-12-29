import logging
import os
import re
from typing import Any, Optional, Dict, List
from sqlalchemy import Boolean, Column, MetaData, String, Table, Text, func, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.orm import AsyncSessionLocal
from app.core.redis import get_redis
from app.core.config import settings
from app.utils.env import get_env, in_k8s, docker_available
from app.services.ai.runtime.agentscope.tool_timeout import (
    AGENT_MAX_TOOLCALL_TIMEOUT_KEY,
    validate_agent_max_toolcall_timeout,
)
from app.services.ai.runtime.agentscope.request_timeout import (
    LLM_REQUEST_READ_TIMEOUT_KEY,
    validate_llm_request_read_timeout,
)
from app.services.ai.runtime.producer_watchdog import (
    PRODUCER_HARD_TIMEOUT_KEY,
    validate_producer_hard_timeout,
)
from app.services.ai.runtime.tool_loop_detector import (
    AGENT_TOOL_LOOP_GLOBAL_LIMIT_KEY,
    validate_agent_tool_loop_global_limit,
)
from app.services.ai.runtime.agentscope.tool_parallel import (
    AGENTSCOPE_PARALLEL_TOOL_EXECUTION_KEY,
    AGENTSCOPE_MAX_CONCURRENT_TOOLS_KEY,
    validate_agentscope_parallel_tool_execution,
    validate_agentscope_max_concurrent_tools,
    set_parallel_tool_execution_enabled,
    set_max_concurrency_limit,
)

logger = logging.getLogger(__name__)

CACHE_PREFIX = "sys_config:"
CACHE_TTL = 300  # 5 minutes
SANDBOX_POLICY_KEY = "sandbox_policy"

#: 委派上限配置键。键名与 ``app/services/ai/tools/agent_delegate_tool.py`` 保持一致；
#: 校验与热更新函数留在该模块，分支内延迟导入——config_service 被几乎每个端点导入，
#: 顶部拉起重型的委派/工具注册表既拖慢启动，也容易绕成循环导入。
DELEGATION_MAX_BATCH_CALLS_KEY = "delegation_max_batch_calls"
DELEGATION_MAX_CALLS_PER_AGENT_KEY = "delegation_max_calls_per_agent"
SANDBOX_POLICY_DOCKER = "docker"
SANDBOX_POLICY_K8S = "k8s"

#: 沙箱通用配置（docker/k8s 均生效）
SANDBOX_AUTO_WARM_KEY = "sandbox_auto_warm"          # 布尔开关，默认开：打开/新建会话时自动预热
SANDBOX_IDLE_TIME_KEY = "sandbox_idle_time"          # 分钟，默认 15：沙箱空闲回收时长
SANDBOX_AUTO_WARM_DEFAULT = "true"
SANDBOX_IDLE_TIME_DEFAULT = "15"

#: 账号自主注册申请开关（默认关闭）。开启后登录页展示「申请账号」入口。
USER_REGISTRATION_ENABLED_KEY = "user_registration_enabled"

#: 资源广场是否向普通用户展示数据集目录。默认开：数据集自助申请是这次新增能力的
#: 核心，默认关等于功能上线了却看不见；留开关是给「只走管理员手工授权」的团队。
RESOURCE_SQUARE_SHOW_DATASETS_KEY = "resource_square_show_datasets"

#: 布尔型开关允许的取值字面量（与前端开关写入的 'true'/'false' 对齐，兼容常见写法）
_BOOLEAN_LITERALS = ("true", "false", "1", "0", "yes", "no", "on", "off")

# 凭据注入策略：界面上是开关和加减器，但 API 可以被直接 PATCH。
# 不校验的话，`secret_policy_max_inject_per_call = "gldfjgl"` 会安静地存进去，
# 读取侧退回默认值——管理员以为改了，实际没生效。
SECRET_FLAG_KEYS = (
    "secret_policy_allow_external_host",
    "secret_policy_allow_script_env",
)
SECRET_MAX_INJECT_KEY = "secret_policy_max_inject_per_call"
SECRET_MAX_INJECT_RANGE = (1, 50)

#: LDAP 相关的整数型配置及其合法区间。
#:
#: 两个值都有「坏值静默回退」的读取路径：
#:   - ldap_timeout 由 ldap_config._as_int(..., 1, 60) 夹取
#:   - login_log_retention_days 由 LoginLogService.purge_expired 夹到 1-3650
#: 不拦住的话，界面存进 "180kk" 也不会报错，实际按 180 天清理日志，
#: 而管理员以为自己配了别的值。
LDAP_INTEGER_KEYS = {
    "ldap_timeout": (1, 60),
    "login_log_retention_days": (30, 3650),
}

#: 枚举型 LDAP 配置及其合法取值。写错不会报错、只会静默换一种语义。
LDAP_ENUM_KEYS = {
    # 协议写错会让 parse_server 直接抛 bad_config，管理员看到的是「登录服务配置有误」
    "ldap_server_protocol": ("ldap", "ldaps"),
    "ldap_initial_status": ("enabled", "pending"),
    "ldap_sync_schedule": ("off", "hourly", "daily", "weekly"),
    "ldap_sync_scope": ("both", "create_only", "refresh_only"),
}

#: 全平台邮件服务（阶段 B）。总开关关闭时任何邮件都不发送，也不阻塞主流程。
EMAIL_SERVICE_ENABLED_KEY = "email_service_enabled"
EMAIL_SMTP_PORT_KEY = "email_smtp_port"
EMAIL_SMTP_SECURITY_KEY = "email_smtp_security"
EMAIL_FROM_ADDRESS_KEY = "email_from_address"

#: SMTP 加密方式允许的取值（none 仅适用于免认证内网中继）
EMAIL_SMTP_SECURITY_VALUES = ("ssl", "starttls", "none")

#: 邮件群发的发送节奏（V230 起，与加列同迁移）。写死常量在多客户现场必然翻车：
#: 内网中继希望「发快点」，受限的云邮箱则需要「发慢点」否则被临时封禁。
EMAIL_BROADCAST_INTERVAL_KEY = "email_broadcast_interval_ms"
EMAIL_BROADCAST_RETRIES_KEY = "email_broadcast_max_retries"
#: 间隔上限一分钟：再长就属于「分批发送」，不是本参数该表达的能力
EMAIL_BROADCAST_INTERVAL_RANGE = (0, 60_000)
EMAIL_BROADCAST_RETRIES_RANGE = (0, 5)

#: 全局 Embedding 配置来源二选一（系统配置 → AI 能力 → Embedding 向量）。
#: 空串用于兼容尚未显式切换来源的存量环境。
EMBED_SOURCE_KEY = "embed_source"
EMBED_SOURCE_VALUES = ("", "registry", "manual")
EMBED_SOURCE_DESCRIPTION = "全局 Embedding 配置来源：registry=从模型管理选择，manual=手动填写独立服务，留空按存量兼容规则解析"

#: 发件人地址形状校验：刻意不 import AuthService，避免 config_service 反向依赖 auth_service。
_EMAIL_SHAPE_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def resolve_effective_sandbox_policy(
    value: Optional[str],
    default: str = "local",
) -> str:
    """解析当前部署环境允许实际执行的沙箱策略。

    无论平台后端运行在宿主机还是 Docker 容器中（挂载 /var/run/docker.sock 后支持 DooD 模式）或 K8s 集群中，
    均原生支持执行用户配置的有效沙箱策略（local / docker / k8s / e2b / ssh）。
    """
    normalized = str(value or default).strip().lower()
    return normalized


# 图像尺寸白名单的每项形状：宽x高。允许 * / X / × 三种分隔符，
# 因为不同渠道文档里写的不是一个符号，管理员照着抄进来很常见。
_IMAGE_SIZE_SHAPE_RE = re.compile(r"^\d{2,5}\s*[xX*×]\s*\d{2,5}$")

#: 图像接口格式的可选值。与 ``image_generation_tool`` 的同名常量保持同一口径：
#: 生图两档、改图三档（改图默认那档就是生图的聊天格式）。
_IMAGE_FORMATS = frozenset({"openai_images", "openai_chat"})
_IMAGE_EDIT_FORMATS = frozenset({"openai_chat", "openai_images_edits", "qwen_images_edits"})


#: 工具结果长度相关的六个配置键（系统配置 → 上下文管理）
TOOL_RESULT_LIMIT_KEYS = frozenset(
    {
        "tool_log_display_max_chars",
        "tool_run_text_plain_max_chars",
        "tool_run_text_catalog_max_chars",
        "tool_run_text_total_max_chars",
        "tool_result_hard_max_chars",
        "agentscope_tool_result_limit",
    }
)


def _tool_result_limit_bounds(key: str) -> tuple[int, int]:
    """边界值只有一处定义（运行时模块），配置校验与运行期收窄必须同口径。"""
    from app.services.ai.runtime.agentscope import tool_result_limits as limits

    if key == limits.HARD_MAX_KEY:
        return limits.HARD_MAX_MIN, limits.HARD_MAX_MAX
    if key == limits.AGENTSCOPE_TOOL_RESULT_LIMIT_KEY:
        return (
            limits.AGENTSCOPE_TOOL_RESULT_LIMIT_MIN,
            limits.AGENTSCOPE_TOOL_RESULT_LIMIT_MAX,
        )
    return limits.LIMIT_MIN, limits.LIMIT_MAX


def _tool_result_limit_unit(key: str) -> str:
    from app.services.ai.runtime.agentscope import tool_result_limits as limits

    if key == limits.AGENTSCOPE_TOOL_RESULT_LIMIT_KEY:
        return "token"
    return "字符"


def validate_config_update(key: str, value: str) -> None:
    """校验系统配置更新是否合法。"""
    if key == EMBED_SOURCE_KEY:
        normalized_source = str(value or "").strip().lower()
        if normalized_source not in EMBED_SOURCE_VALUES:
            raise ValueError("embed_source 仅允许为空、registry 或 manual")
    elif key == AGENT_MAX_TOOLCALL_TIMEOUT_KEY:
        validate_agent_max_toolcall_timeout(value)
    elif key == PRODUCER_HARD_TIMEOUT_KEY:
        # 紧挨工具超时：两者是「整轮」与「单个工具」的关系，配错方向最容易被忽略。
        validate_producer_hard_timeout(value)
    elif key == LLM_REQUEST_READ_TIMEOUT_KEY:
        validate_llm_request_read_timeout(value)
    elif key == AGENT_TOOL_LOOP_GLOBAL_LIMIT_KEY:
        validate_agent_tool_loop_global_limit(value)
    elif key == AGENTSCOPE_PARALLEL_TOOL_EXECUTION_KEY:
        enabled = validate_agentscope_parallel_tool_execution(value)
        set_parallel_tool_execution_enabled(enabled)
    elif key == AGENTSCOPE_MAX_CONCURRENT_TOOLS_KEY:
        limit = validate_agentscope_max_concurrent_tools(value)
        set_max_concurrency_limit(limit)
    elif key == DELEGATION_MAX_BATCH_CALLS_KEY:
        # 委派上限：校验 + 立即热更新模块内上限与工具描述（模型下一轮就能看到新约束）
        from app.services.ai.tools.agent_delegate_tool import (
            set_max_batch_delegation_calls,
            validate_max_batch_delegation_calls,
        )

        set_max_batch_delegation_calls(validate_max_batch_delegation_calls(value))
    elif key == DELEGATION_MAX_CALLS_PER_AGENT_KEY:
        from app.services.ai.tools.agent_delegate_tool import (
            set_max_delegation_calls_per_agent,
            validate_max_delegation_calls_per_agent,
        )

        set_max_delegation_calls_per_agent(validate_max_delegation_calls_per_agent(value))
    elif key in TOOL_RESULT_LIMIT_KEYS:
        # 这六项决定「工具结果能留多长」，读取侧遇到非法值会回落默认/收窄边界，界面上
        # 却照旧显示用户填的值——先拦住，避免「保存成功但没生效」。
        unit = _tool_result_limit_unit(key)
        raw = str(value or "").strip()
        if not raw:
            raise ValueError(f"{key} 不能为空，必须填写正整数（单位：{unit}）")
        try:
            limit = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} 必须是正整数（单位：{unit}）") from exc
        low, high = _tool_result_limit_bounds(key)
        if not (low <= limit <= high):
            raise ValueError(f"{key} 必须在 {low}-{high} 之间（单位：{unit}）")
    elif key in (
        "skill_catalog_max_chars",
        "skill_catalog_desc_chars",
        "skill_catalog_max_entries",
    ):
        # 三项预算读取侧都做「非法回退 / 越界钳制」；写入侧必须拒绝，
        # 否则界面提示保存成功，运行时却是另一套数值。边界集中在 catalog。
        from app.services.ai.skills.catalog import validate_skill_catalog_setting

        validate_skill_catalog_setting(key, value)
    elif key in (
        "knowledge_quota_max_datasets_per_user",
        "knowledge_quota_max_documents_per_dataset",
    ):
        # 非法整数在这一步就拦住：读取侧（KnowledgeQuotaService）遇到坏值会静默回退默认值，
        # 管理员会以为改成功了、实际没生效。
        try:
            int(str(value or "").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} 必须是整数（填 0 表示不限）") from exc
    elif key in ("image_api_format", "image_api_format_edit"):
        # 协议值只在界面下拉里选，但接口能被直接调；存进一个后端认不出的值，
        # 读取侧会静默回落默认协议，管理员看到的是「我明明选了 X」却跑的是 Y。
        allowed = (
            _IMAGE_EDIT_FORMATS if key == "image_api_format_edit" else _IMAGE_FORMATS
        )
        if str(value or "").strip() not in allowed:
            raise ValueError(
                f"{key} 仅允许：{'、'.join(sorted(allowed))}"
            )
    elif key == "image_allowed_sizes":
        # 空白名单在后端语义是「不限制尺寸」（load_image_generation_config 用它当白名单，
        # 空集合被当成「随便传」）。管理员清空通常只是想重填，但保存下去就整条放行了，
        # 界面上还看不出来。在写入这一步拦住，比事后查「怎么什么尺寸都过了」便宜。
        items = [item.strip() for item in str(value or "").split(",") if item.strip()]
        if not items:
            raise ValueError("可出图尺寸至少要保留一个，不能清空")
        bad = [item for item in items if not _IMAGE_SIZE_SHAPE_RE.match(item)]
        if bad:
            raise ValueError(
                f"尺寸「{'、'.join(bad)}」格式不对，必须写成 宽x高（例如 1024x1024）"
            )
    elif key in SECRET_FLAG_KEYS:
        # 只收 0/1：这三个值最终由 _as_bool 解析，收 "yes"/"on" 会让「界面上只有
        # 开和关」和「库里存了什么」两套口径并存
        if str(value or "").strip() not in ("0", "1"):
            raise ValueError(f"{key} 仅允许 0 或 1")
    elif key == SECRET_MAX_INJECT_KEY:
        try:
            limit = int(str(value or "").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("单次注入上限必须是整数（1-50）") from exc
        low, high = SECRET_MAX_INJECT_RANGE
        if not (low <= limit <= high):
            raise ValueError(f"单次注入上限必须在 {low}-{high} 之间")
    elif key in LDAP_ENUM_KEYS:
        # 这四个键写错不会报错，只会「静默按别的语义跑」：
        #   provision_mode 拼错 → 除 jit 外一律按拒绝处理（新人进不来）
        #   initial_status 拼错 → 按 enabled 处理（待审核形同虚设）
        #   sync_schedule 拼错 → 调度器拿不到 cron，同步静默不跑
        #   sync_scope 拼错 → 两侧都不处理，同步空转
        allowed = LDAP_ENUM_KEYS[key]
        if str(value or "").strip().lower() not in allowed:
            raise ValueError(f"{key} 仅允许：{'、'.join(sorted(allowed))}")
    elif key == "ldap_user_filter":
        # 过滤器写错时登录只会返回 500/bad_config，而管理员看到的现象是
        # 「所有人都登不进来」—— 在写入这一步就拦住括号不配对的情况。
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("ldap_user_filter 不能为空（留空会退化成默认范围，容易误判）")
        depth = 0
        for ch in raw:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    raise ValueError("ldap_user_filter 括号不配对：多了一个 )")
        if depth != 0:
            raise ValueError("ldap_user_filter 括号不配对：缺少 )")
        if not raw.startswith("("):
            raise ValueError("ldap_user_filter 必须以 ( 开头")
    elif key == "ldap_attr_map":
        # 坏 JSON 会被 _parse_attr_map 静默回落成默认映射 ——
        # 界面显示「保存成功」，实际整份字段映射被重置，全量同步后姓名邮箱全错。
        import json as _json

        try:
            parsed = _json.loads(str(value or ""))
        except (TypeError, ValueError) as exc:
            raise ValueError("ldap_attr_map 必须是合法 JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("ldap_attr_map 必须是 JSON 对象")
        if not str(parsed.get("user_name") or "").strip():
            raise ValueError("ldap_attr_map.user_name 必填（登录名比对属性）")
    elif key == "ldap_default_business_roles":
        import json as _json

        try:
            roles = _json.loads(str(value or "[]"))
        except (TypeError, ValueError) as exc:
            raise ValueError("ldap_default_business_roles 必须是 JSON 数组") from exc
        if not isinstance(roles, list):
            raise ValueError("ldap_default_business_roles 必须是 JSON 数组")
        for item in roles:
            try:
                int(item)
            except (TypeError, ValueError) as exc:
                raise ValueError("ldap_default_business_roles 只能包含整数角色 ID") from exc
    elif key in LDAP_INTEGER_KEYS:
        # 读取侧遇到坏值会静默回退默认（ldap_timeout → 10、保留天数 → 180），
        # 管理员看到「保存成功」但其实没生效 —— 在写入这一步拦住。
        low, high = LDAP_INTEGER_KEYS[key]
        try:
            number = int(str(value or "").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} 必须是整数（{low}-{high}）") from exc
        if not (low <= number <= high):
            raise ValueError(f"{key} 必须在 {low}-{high} 之间")
    elif key == SANDBOX_AUTO_WARM_KEY:
        normalized = str(value or "").strip().lower()
        if normalized not in _BOOLEAN_LITERALS:
            raise ValueError("sandbox_auto_warm 仅允许 true/false")
    elif key == USER_REGISTRATION_ENABLED_KEY:
        normalized = str(value or "").strip().lower()
        if normalized not in _BOOLEAN_LITERALS:
            raise ValueError("user_registration_enabled 仅允许 true/false")
    elif key == RESOURCE_SQUARE_SHOW_DATASETS_KEY:
        normalized = str(value or "").strip().lower()
        if normalized not in _BOOLEAN_LITERALS:
            raise ValueError("resource_square_show_datasets 仅允许 true/false")
    elif key == SANDBOX_IDLE_TIME_KEY:
        try:
            minutes = float(str(value or "").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("sandbox_idle_time 必须为正数（分钟）") from exc
        if minutes <= 0:
            raise ValueError("sandbox_idle_time 必须大于 0（分钟）")
    elif key == EMAIL_SERVICE_ENABLED_KEY:
        normalized = str(value or "").strip().lower()
        if normalized not in _BOOLEAN_LITERALS:
            raise ValueError("email_service_enabled 仅允许 true/false")
    elif key == EMAIL_SMTP_PORT_KEY:
        # 允许空串（尚未填写），非空时必须是合法端口
        text = str(value or "").strip()
        if text:
            try:
                port = int(text)
            except (TypeError, ValueError) as exc:
                raise ValueError("email_smtp_port 必须是整数") from exc
            if not (1 <= port <= 65535):
                raise ValueError("email_smtp_port 必须在 1-65535 之间")
    elif key == EMAIL_SMTP_SECURITY_KEY:
        normalized = str(value or "").strip().lower()
        if normalized not in EMAIL_SMTP_SECURITY_VALUES:
            raise ValueError("email_smtp_security 仅允许 ssl/starttls/none")
    elif key == EMAIL_FROM_ADDRESS_KEY:
        # 允许空串（留空则回退到 SMTP 登录账号）；非空时必须是像样的邮箱。
        # 刻意不校验「开启时必须填全」：管理员常需分步填写，配置不完整时由运行期
        # 给出明确错误，并由「测试发送」按钮引导补齐。
        text = str(value or "").strip()
        if text and not _EMAIL_SHAPE_RE.match(text):
            raise ValueError("email_from_address 格式不正确")
    elif key == EMAIL_BROADCAST_INTERVAL_KEY:
        # 读取侧对脏值会静默回落到 300ms，界面上却显示管理员填的值——先拦住
        try:
            interval = int(str(value or "").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("email_broadcast_interval_ms 必须是整数（毫秒）") from exc
        low, high = EMAIL_BROADCAST_INTERVAL_RANGE
        if not (low <= interval <= high):
            raise ValueError(f"邮件群发间隔必须在 {low}-{high} 毫秒之间")
    elif key == EMAIL_BROADCAST_RETRIES_KEY:
        try:
            retries = int(str(value or "").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("email_broadcast_max_retries 必须是整数") from exc
        low, high = EMAIL_BROADCAST_RETRIES_RANGE
        if not (low <= retries <= high):
            raise ValueError(f"邮件群发重试次数必须在 {low}-{high} 之间")
    elif str(key).startswith("oauth2_"):
        # OAuth2 登录配置集中校验（URL / 布尔 / scope / 角色 JSON / 初始状态）。
        # 入口懒加载，避免 ConfigService 与 oauth2_config 在启动时相互 import。
        from app.services.oauth2_config import validate_oauth2_config_value

        validate_oauth2_config_value(str(key), value)

_SYSTEM_CONFIGS_TABLE = Table(
    "system_configs",
    MetaData(),
    Column("key", String(255), primary_key=True, quote=True),
    Column("value", Text),
    Column("description", Text),
    Column("category", String(100)),
    Column("is_secret", Boolean),
)


def build_system_config_upsert_statement(
    *,
    key: str,
    value: str,
    description: Optional[str],
    category: str,
    is_secret: bool,
    dialect_name: str,
):
    """Build a dialect-native system configuration upsert statement."""
    values = {
        "key": key,
        "value": value,
        "description": description,
        "category": category,
        "is_secret": is_secret,
    }
    normalized_dialect = dialect_name.strip().lower()
    if normalized_dialect == "postgresql":
        statement = postgresql_insert(_SYSTEM_CONFIGS_TABLE).values(**values)
        return statement.on_conflict_do_update(
            index_elements=[_SYSTEM_CONFIGS_TABLE.c.key],
            set_={
                "value": statement.excluded.value,
                "description": func.coalesce(
                    statement.excluded.description,
                    _SYSTEM_CONFIGS_TABLE.c.description,
                ),
                "category": func.coalesce(
                    statement.excluded.category,
                    _SYSTEM_CONFIGS_TABLE.c.category,
                ),
                "is_secret": func.coalesce(
                    statement.excluded.is_secret,
                    _SYSTEM_CONFIGS_TABLE.c.is_secret,
                ),
            },
        )
    if normalized_dialect == "mysql":
        statement = mysql_insert(_SYSTEM_CONFIGS_TABLE).values(**values)
        return statement.on_duplicate_key_update(
            value=statement.inserted.value,
            description=func.coalesce(
                statement.inserted.description,
                _SYSTEM_CONFIGS_TABLE.c.description,
            ),
            category=func.coalesce(
                statement.inserted.category,
                _SYSTEM_CONFIGS_TABLE.c.category,
            ),
            is_secret=func.coalesce(
                statement.inserted.is_secret,
                _SYSTEM_CONFIGS_TABLE.c.is_secret,
            ),
        )
    raise ValueError(f"Unsupported SQL dialect: {dialect_name}")


def _session_dialect_name(session: AsyncSession) -> str:
    try:
        return session.get_bind().dialect.name
    except Exception:
        return settings.normalized_database_type

class ConfigService:
    
    # Memory Cache for get_all_from_db
    _all_configs_cache: Optional[Dict[str, dict]] = None
    _all_configs_last_fetched: float = 0
    _ALL_CONFIGS_TTL = 60.0  # 60 seconds

    @staticmethod
    async def get_all_from_db() -> Dict[str, dict]:
        """
        Retrieves all configs from DB.
        Returns a dict: { key: { value, description, category, is_secret } }
        Now uses short-term memory cache (60s).
        """
        import time
        if ConfigService._all_configs_cache and (time.time() - ConfigService._all_configs_last_fetched < ConfigService._ALL_CONFIGS_TTL):
            return ConfigService._all_configs_cache

        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(
                    _SYSTEM_CONFIGS_TABLE.c.key,
                    _SYSTEM_CONFIGS_TABLE.c.value,
                    _SYSTEM_CONFIGS_TABLE.c.description,
                    _SYSTEM_CONFIGS_TABLE.c.category,
                    _SYSTEM_CONFIGS_TABLE.c.is_secret,
                )
            )
            rows = result.fetchall()
            configs = {}
            for row in rows:
                configs[row[0]] = {
                    "value": row[1],
                    "description": row[2],
                    "category": row[3],
                    "is_secret": bool(row[4])
                }
            
            # Update Cache
            ConfigService._all_configs_cache = configs
            ConfigService._all_configs_last_fetched = time.time()
            
            return configs

    @staticmethod
    async def get(key: str, default: Optional[str] = None) -> Optional[str]:
        """
        Get configuration value.
        Strategy:
        1. Check Redis Cache
        2. Check DB
        3. Return Default
        """
        # 1. Check Redis
        redis = await get_redis()
        if redis:
            cached_val = await redis.get(f"{CACHE_PREFIX}{key}")
            # 空串不能当缓存命中直接返回：写入侧会把库里的空值也缓存成 ""，
            # 之后每次读都拿到 ""，与「首次读空值回落到 default」不一致——
            # 同一个配置项一会儿有默认值、一会儿是空，取决于读过几次。
            if cached_val is not None and cached_val != "":
                return cached_val
        
        # 2. Check DB
        db_val = None
        try:
            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(_SYSTEM_CONFIGS_TABLE.c.value).where(
                        _SYSTEM_CONFIGS_TABLE.c.key == key
                    )
                )
                row = result.fetchone()
                if row:
                    db_val = row[0]
                    # Cache it if found (even if empty string)
                    if redis:
                        await redis.set(f"{CACHE_PREFIX}{key}", db_val, ex=CACHE_TTL)
        except Exception as e:
            logger.error(f"Failed to fetch config '{key}' from DB: {e}")
        
        if db_val is not None and db_val != "":
             return db_val
             
        # 3. Default
        return default

    @staticmethod
    async def get_many(defaults: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
        """批量读取一组配置；沿用 get 的缓存、空值和默认值语义。"""
        if not defaults:
            return {}
        values = dict(defaults)
        redis = await get_redis()
        keys = list(defaults)
        cached = await redis.mget([f"{CACHE_PREFIX}{key}" for key in keys]) if redis else [None] * len(keys)
        missing = []
        for key, value in zip(keys, cached):
            if value is None:
                missing.append(key)
            else:
                values[key] = value
        if not missing:
            return values
        try:
            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(_SYSTEM_CONFIGS_TABLE.c.key, _SYSTEM_CONFIGS_TABLE.c.value)
                    .where(_SYSTEM_CONFIGS_TABLE.c.key.in_(missing))
                )
                rows = result.fetchall()
            if redis:
                pipe = redis.pipeline(transaction=False)
                for key, value in rows:
                    pipe.set(f"{CACHE_PREFIX}{key}", value, ex=CACHE_TTL)
                if rows:
                    await pipe.execute()
            for key, value in rows:
                if value is not None and value != "":
                    values[key] = value
        except Exception as exc:
            logger.error("Failed to fetch config batch: %s", exc)
        return values

    @staticmethod
    async def _notify_app_public_url_changed() -> None:
        """对外地址变更后刷新 MCP 白名单（惰性导入避免与 MCP 模块循环依赖）。"""
        try:
            from app.services.mcp.public_url import refresh_mcp_public_url

            await refresh_mcp_public_url()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to refresh MCP public url after config change: %s", exc)

    @staticmethod
    def _mask_secret_for_display(value: Any) -> str:
        """与配置列表（get_all_configs_grouped）完全一致的密钥脱敏规则。"""
        text_value = "" if value is None else str(value)
        if not text_value:
            return ""
        if len(text_value) > 8:
            return f"{text_value[:3]}****{text_value[-4:]}"
        return "****"

    @staticmethod
    async def set_config(
        key: str, 
        value: str, 
        description: Optional[str] = None, 
        category: str = "general", 
        is_secret: bool = False,
        changed_by: str = "system",
        change_reason: Optional[str] = None,
        db: Optional[AsyncSession] = None
    ) -> bool:
        """
        Set configuration value in DB and update Redis.
        Now supports Audit Logging.
        """
        validate_config_update(key, value)
        from app.services.oauth2_config import (
            OAUTH2_SECRET_KEY,
            prepare_oauth2_config_value,
        )
        from app.services.auth_service import AuthService
        session, is_local = await AuthService._get_session(db)
        try:
            # 1. Fetch old value for audit
            result = await session.execute(
                select(
                    _SYSTEM_CONFIGS_TABLE.c.value,
                    _SYSTEM_CONFIGS_TABLE.c.is_secret,
                ).where(
                    _SYSTEM_CONFIGS_TABLE.c.key == key
                )
            )
            row = result.fetchone()
            old_value = row[0] if row else None
            old_is_secret = bool(row[1]) if row and row[1] is not None else False
            change_type = "UPDATE" if row else "CREATE"

            # 前端回显的是掩码。只有与旧值生成的掩码完全相等时才跳过覆盖，
            # 避免把「恰好包含 **** 的合法新密钥」误判成未修改。
            if (
                (old_is_secret or key == OAUTH2_SECRET_KEY)
                and old_value is not None
                and "****" in str(value)
                and str(value) == ConfigService._mask_secret_for_display(old_value)
            ):
                logger.info("配置项 %s 为敏感配置且仍是脱敏掩码，跳过覆盖", key)
                return False

            # Client Secret 只允许密文落库；审计、Redis 缓存也复用同一份存储值。
            value = prepare_oauth2_config_value(key, value)
            audit_old_value = old_value
            if key == OAUTH2_SECRET_KEY and old_value:
                # 兼容升级前手工写入的明文密钥：历史表里也只放版本化密文，
                # 不能让第一次轮换把旧明文复制进审计。
                audit_old_value = prepare_oauth2_config_value(key, str(old_value))

            # 2. Upsert config with the active SQL dialect.
            await session.execute(
                build_system_config_upsert_statement(
                    key=key,
                    value=value,
                    description=description,
                    category=category,
                    is_secret=is_secret,
                    dialect_name=_session_dialect_name(session),
                )
            )
            
            # 3. Insert Audit Log
            # Only log if value changed or it's a new key
            if old_value != value:
                audit_sql = """
                    INSERT INTO system_config_history 
                    (config_key, old_value, new_value, description, changed_by, change_type)
                    VALUES (:key, :old_value, :new_value, :audit_desc, :changed_by, :change_type)
                """
                # Use provided change_reason if available, else description, else generic
                audit_desc = change_reason or description or "Config updated via set_config"
                
                await session.execute(text(audit_sql), {
                    "key": key, 
                    "old_value": audit_old_value,
                    "new_value": value, 
                    "audit_desc": audit_desc, 
                    "changed_by": changed_by, 
                    "change_type": change_type
                })
            
            await session.commit()
            
        except Exception:
            await session.rollback()
            raise
        finally:
            if is_local:
                await session.close()
        
        redis = await get_redis()
        if redis:
            await redis.set(f"{CACHE_PREFIX}{key}", value, ex=CACHE_TTL)
            logger.info(f"Config '{key}' updated in DB and Redis. Audit log created.")
        
        # Invalidate Memory Cache
        ConfigService._all_configs_cache = None
        # 对外访问地址变更后立刻刷新 MCP 白名单，否则要重启后端才生效
        if key == "app_public_url":
            await ConfigService._notify_app_public_url_changed()
            
        return old_value != value

    @staticmethod
    async def get_all_configs_grouped() -> Dict[str, List[dict]]:
        """
        Get all configs grouped by category for UI display.
        Secrets are masked.
        """
        configs = await ConfigService.get_all_from_db()
        grouped = {}
        
        for key, data in configs.items():
            cat = data['category']
            if cat in {'branding', 'internal'}:
                continue
            if cat not in grouped:
                grouped[cat] = []
            
            # Mask secret
            display_value = data['value']
            if data['is_secret'] and display_value:
                display_value = ConfigService._mask_secret_for_display(display_value)
            if key == SANDBOX_POLICY_KEY:
                display_value = resolve_effective_sandbox_policy(display_value)

            grouped[cat].append({
                "key": key,
                "value": display_value, # Masked for display
                "description": data['description'],
                "is_secret": data['is_secret'],
                "readonly": False
            })
            
        # 追加平台运行环境的只读探测结果（不落库），供前端按部署形态动态展示 local 文案
        # local 沙箱策略 = 在后端进程内直接执行，而后端进程可能跑在宿主机或平台自身的 Docker 容器里
        grouped.setdefault("sandbox", []).append({
            "key": "sandbox_runtime_env",
            "value": get_env(),  # "docker" | "host"
            "description": "平台后端进程运行环境（自动探测）：docker=平台部署在容器内，host=平台运行在宿主机。local 沙箱策略即在该环境内直接执行。",
            "is_secret": False,
            "readonly": True
        })

        # 追加平台后端是否运行在 Kubernetes Pod 内的只读探测结果（不落库）。
        # k8s 沙箱策略依赖 in-cluster 凭证（load_incluster_config）动态创建 Pod/PVC，
        # 因此仅当平台后端自身跑在 K8s 里时该策略才可用；宿主机/普通 Docker 部署时前端据此禁用 k8s 选项。
        grouped.setdefault("sandbox", []).append({
            "key": "sandbox_runtime_in_k8s",
            "value": "true" if in_k8s() else "false",
            "description": "平台后端是否运行在 Kubernetes Pod 内（自动探测）。仅当为 true 时，sandbox_policy 的 k8s 沙箱策略才可选可用。",
            "is_secret": False,
            "readonly": True
        })

        # 追加 Docker daemon 可用性只读探测结果（不落库）。
        # docker 沙箱通过 docker SDK from_env 连接 daemon（DOCKER_HOST 或 /var/run/docker.sock）。
        # 宿主机/普通 Docker 默认可用；K8s Pod 未挂载 socket 且未配 DOCKER_HOST 时不可用，前端据此禁用 docker 选项。
        grouped.setdefault("sandbox", []).append({
            "key": "sandbox_docker_available",
            "value": "true" if docker_available() else "false",
            "description": "当前环境能否连接 Docker daemon（自动探测）：显式配置了 DOCKER_HOST 或存在 /var/run/docker.sock 即判定可用。为 false 时 sandbox_policy 的 docker 沙箱策略不可选。",
            "is_secret": False,
            "readonly": True
        })

        # 追加平台后端是否安装了 sshpass / ssh CLI 的只读探测结果（不落库）。
        # ssh 沙箱策略在密码认证模式下依赖平台主机的 sshpass CLI 传递密码，私钥认证无需 sshpass。
        import shutil
        has_sshpass = shutil.which("sshpass") is not None
        has_ssh_cli = shutil.which("ssh") is not None
        grouped.setdefault("sandbox", []).append({
            "key": "sandbox_ssh_has_sshpass",
            "value": "true" if has_sshpass else "false",
            "description": "平台后端环境 sshpass CLI 探测结果（只读）：true=已就绪，false=未安装（密码认证不可用）。",
            "is_secret": False,
            "readonly": True
        })
        grouped.setdefault("sandbox", []).append({
            "key": "sandbox_ssh_has_ssh_cli",
            "value": "true" if has_ssh_cli else "false",
            "description": "平台后端环境 OpenSSH 客户端探测结果（只读）：true=已就绪，false=未安装。",
            "is_secret": False,
            "readonly": True
        })
            
        return grouped

    @staticmethod
    async def _update_config_value_with_status(
        key: str,
        value: str,
        changed_by: str = "system",
        change_reason: Optional[str] = None,
    ) -> str:
        """更新配置值并返回细粒度状态：``updated`` / ``masked_skipped`` / ``unchanged``。"""
        validate_config_update(key, value)
        old_value = None  # Initialize old_value outside the session block
        persisted_value = value
        async with AsyncSessionLocal() as session:
            try:
                # 1. Fetch old value and secret flag
                result = await session.execute(
                    select(_SYSTEM_CONFIGS_TABLE.c.value, _SYSTEM_CONFIGS_TABLE.c.is_secret).where(
                        _SYSTEM_CONFIGS_TABLE.c.key == key
                    )
                )
                row = result.fetchone()
                old_value = row[0] if row else None
                is_secret = bool(row[1]) if row and row[1] is not None else False

                from app.services.oauth2_config import (
                    OAUTH2_SECRET_KEY,
                    prepare_oauth2_config_value,
                )

                # 避免前端回显的脱敏掩码覆盖已存在的敏感配置。只认「旧值的精确掩码」，
                # 合法新密钥里恰好包含 **** 时仍可正常轮换。
                if (
                    (is_secret or key == OAUTH2_SECRET_KEY)
                    and old_value is not None
                    and "****" in value
                    and value == ConfigService._mask_secret_for_display(old_value)
                ):
                    logger.info("配置项 %s 为敏感配置且包含脱敏掩码，跳过覆盖以保留原始有效密钥", key)
                    return "masked_skipped"

                # Logic if exists:
                if old_value is not None:
                    # OAuth2 Client Secret 仅在确认要直接 UPDATE 时加密落库；
                    # 若 old_value is None，把原始值交给 set_config 统一校验与加密，
                    # 避免长明文先加密膨胀后再被 set_config 的长度上限误拒。
                    value = prepare_oauth2_config_value(key, value)
                    persisted_value = value
                    audit_old_value = old_value
                    if key == OAUTH2_SECRET_KEY and old_value:
                        audit_old_value = prepare_oauth2_config_value(key, str(old_value))

                    # 2. Update value
                    await session.execute(
                        update(_SYSTEM_CONFIGS_TABLE)
                        .where(_SYSTEM_CONFIGS_TABLE.c.key == key)
                        .values(value=value)
                    )
                    
                    # 3. Audit Log
                    if old_value != value:
                        audit_sql = """
                            INSERT INTO system_config_history 
                            (config_key, old_value, new_value, description, changed_by, change_type)
                            VALUES (:key, :old_value, :value, :audit_desc, :changed_by, 'UPDATE')
                        """
                        audit_desc = change_reason or "Value updated"
                        await session.execute(text(audit_sql), {
                            "key": key, 
                            "old_value": audit_old_value,
                            "value": value, 
                            "audit_desc": audit_desc, 
                            "changed_by": changed_by
                        })
                    
                    await session.commit()
            except Exception:
                await session.rollback()
                raise

        if old_value is None:
            # Fallback to set_config outside of the session block
            if str(key).startswith("oauth2_"):
                from app.services.oauth2_config import OAUTH2_SECRET_KEY

                # 迁移没跑时 OAuth2 键会走 fallback，不能以默认 general / 非密钥元数据
                # 建行；否则后续掩码保护失效，迁移的 INSERT IGNORE 也不会修正。
                changed = await ConfigService.set_config(
                    key,
                    value,
                    description="OAuth2 登录配置",
                    category="login",
                    is_secret=key == OAUTH2_SECRET_KEY,
                    changed_by=changed_by,
                    change_reason=change_reason,
                )
                return "updated" if changed else "unchanged"
            if key == EMBED_SOURCE_KEY:
                changed = await ConfigService.set_config(
                    key,
                    value,
                    description=EMBED_SOURCE_DESCRIPTION,
                    category="agent",
                    is_secret=False,
                    changed_by=changed_by,
                    change_reason=change_reason,
                )
                return "updated" if changed else "unchanged"
            changed = await ConfigService.set_config(
                key, value, changed_by=changed_by, change_reason=change_reason
            )
            return "updated" if changed else "unchanged"
        
        redis = await get_redis()
        if redis:
            await redis.set(f"{CACHE_PREFIX}{key}", persisted_value, ex=CACHE_TTL)
            logger.info(f"Config '{key}' value updated. Audit log created.")
        
        # Invalidate Memory Cache
        ConfigService._all_configs_cache = None
        # 对外访问地址变更后立刻刷新 MCP 白名单，否则要重启后端才生效
        if key == "app_public_url":
            await ConfigService._notify_app_public_url_changed()
            
        return "updated" if old_value != persisted_value else "unchanged"

    @staticmethod
    async def update_config_value(key: str, value: str, changed_by: str = "system", change_reason: Optional[str] = None) -> bool:
        """
        Update ONLY the configuration value in DB and Redis.
        Preserves other fields (category, description, is_secret).
        """
        status_code = await ConfigService._update_config_value_with_status(
            key, value, changed_by=changed_by, change_reason=change_reason
        )
        return status_code == "updated"

    @staticmethod
    async def bulk_update(updates: List[dict], changed_by: str = "system") -> dict:
        """
        Bulk update configs.
        updates: [{key, value}, ...]

        返回 ``{"updated": [key...], "skipped": [{"key", "reason"}...]}``。
        ``skipped`` 必须回给前端：``update_config_value`` 遇到与旧值完全一致的脱敏掩码时会
        直接跳过（保留库里的真实密钥），管理员却只看到「保存成功」，
        以为密钥已经换成新的了——库里还是旧的，这类不一致靠日志根本查不出来。
        """
        # 先整体校验，避免同一批配置在遇到被禁用的 docker 策略后只写入前半部分。
        for item in updates:
            key = item.get("key")
            val = item.get("value")
            if key is not None and val is not None:
                validate_config_update(str(key), str(val))

        updated: List[str] = []
        skipped: List[dict] = []
        for item in updates:
            key = item.get('key')
            val = item.get('value')
            if key is None or val is None:
                continue
            status_code = await ConfigService._update_config_value_with_status(
                key, val, changed_by=changed_by, change_reason="Bulk update"
            )
            if status_code == "updated":
                updated.append(str(key))
            elif status_code == "masked_skipped":
                # 只有真正命中脱敏掩码保护时才提示原密钥未改动；
                # 普通配置项或含 **** 的合法新密钥若因值相同未变，归入「值没有变化」。
                skipped.append(
                    {"key": str(key), "reason": "这是脱敏后的原密钥，未改动；要更换请完整填写新密钥"}
                )
            else:
                skipped.append({"key": str(key), "reason": "值没有变化"})
        return {"updated": updated, "skipped": skipped}

    # 名字里带这些词的一律当作密钥处理：历史表存的是明文，界面上不该原样回显
    _SECRET_KEY_MARKERS = ("key", "secret", "token", "password", "passwd", "credential")

    @staticmethod
    def _mask_history_value(key: str, value: Any) -> Any:
        """对密钥类配置的历史值做掩码。"""
        if value is None:
            return value
        text_value = str(value)
        lowered = str(key or "").lower()
        if not any(marker in lowered for marker in ConfigService._SECRET_KEY_MARKERS):
            return value
        if len(text_value) <= 8:
            return "***"
        return f"{text_value[:4]}***{text_value[-4:]}"

    @staticmethod
    async def get_config_history(key: str, limit: int = 50, mask_secret: bool = False) -> List[dict]:
        """
        Get history of a specific configuration key.

        ``mask_secret=True`` 时对密钥类键的历史值做掩码。历史表里 old/new 是明文，
        通过提示词历史这类「旁路」接口回显等于把密钥历史直接交出去。
        """
        async with AsyncSessionLocal() as session:
            sql = """
                SELECT id, config_key, old_value, new_value, description, changed_by, change_type, created_at
                FROM system_config_history
                WHERE config_key = :key
                ORDER BY created_at DESC
                LIMIT :limit
            """
            result = await session.execute(text(sql), {"key": key, "limit": limit})
            rows = result.fetchall()
            
            history = []
            for r in rows:
                history.append({
                    "id": r[0],
                    "config_key": r[1],
                    "old_value": ConfigService._mask_history_value(r[1], r[2])
                    if mask_secret
                    else r[2],
                    "new_value": ConfigService._mask_history_value(r[1], r[3])
                    if mask_secret
                    else r[3],
                    "description": r[4],
                    "changed_by": r[5],
                    "change_type": r[6],
                    "created_at": r[7].strftime("%Y-%m-%d %H:%M:%S") if r[7] else ""
                })
            return history
