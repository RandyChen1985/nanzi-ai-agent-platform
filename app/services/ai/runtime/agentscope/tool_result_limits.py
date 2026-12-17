"""工具结果长度上限的运行时口径。

工具结果有几套长度口径，此前都写死在代码里（展示 500 字符、跨轮单条 800、清单型 3400、
整轮合计 4000）。写死的代价是线上出现「第二轮追问时模型看不到上一轮查询的完整结果」时
只能改代码发版，因此收敛到系统配置页「上下文管理」分组，运行期读取、改完下一轮即生效。

四项的分工（都在 `agent_context` 分组）：

* ``tool_log_display_max_chars``：会话「执行过程」里给用户看的工具输出上限，**只影响展示**；
* ``tool_run_text_plain_max_chars``：单个普通工具结果带进下一轮对话的字符上限；
* ``tool_run_text_catalog_max_chars``：清单类结果（技能/数据集等列表）的单条上限。这类结果
  被截断时模型的错误不是「看不全」，而是理直气壮地说「不存在」，所以单独给更大预算；
* ``tool_run_text_total_max_chars``：一轮里所有工具结果的合计上限，超出后整行淘汰。

另有两个当前轮工具结果的上限也在本模块集中定义：

* ``tool_result_hard_max_chars``：平台侧字符兜底上限（默认 1,000,000）；
* ``agentscope_tool_result_limit``：AgentScope 单条工具结果的 token 上限（默认 65,536），
  超过后由框架把尾部写入工作区文件；它不是整段上下文上限。

读取失败一律回落默认值：配置读不到不该让整轮对话失败，也不该把上限变成 0 导致全空。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict

#: 会话时间线里工具输出的展示上限（仅页面展示，不进模型上下文）
DEFAULT_DISPLAY_MAX_CHARS = 4000
#: 跨轮重建上下文时，单条普通工具结果的上限
DEFAULT_PLAIN_MAX_CHARS = 8000
#: 跨轮重建上下文时，单条清单型工具结果的上限
DEFAULT_CATALOG_MAX_CHARS = 8000
#: 跨轮重建上下文时，一轮所有工具结果的合计上限
DEFAULT_TOTAL_MAX_CHARS = 32000

DISPLAY_MAX_KEY = "tool_log_display_max_chars"
PLAIN_MAX_KEY = "tool_run_text_plain_max_chars"
CATALOG_MAX_KEY = "tool_run_text_catalog_max_chars"
TOTAL_MAX_KEY = "tool_run_text_total_max_chars"

#: 下限：再小就没有信息量了（比如 0 会让所有工具结果变成空串）
_MIN_LIMIT = 200
#: 上限：防止误填把一轮上下文撑爆（32 万字符 ≈ 32 万 token 量级）
_MAX_LIMIT = 320_000

#: 对外公开的边界（配置页校验要用，避免两处各写一份数字）
LIMIT_MIN = _MIN_LIMIT
LIMIT_MAX = _MAX_LIMIT

#: 平台侧单个工具结果的绝对上限：只用于兜底防超大返回撑爆内存。
#: 正常超长交给 AgentScope 的 ``tool_result_limit`` 按 token 卸载到工作区文件。
DEFAULT_HARD_MAX_CHARS = 1_000_000
HARD_MAX_KEY = "tool_result_hard_max_chars"
HARD_MAX_MIN = _MIN_LIMIT
HARD_MAX_MAX = 10_000_000
#: 读取硬上限配置的短超时（秒）：格式化发生在工具执行超时框之外，不能因慢 DB/Redis 拖住返回。
HARD_MAX_LOAD_TIMEOUT_SECONDS = 1.0

#: AgentScope 单条工具结果的 token 上限（框架层卸载阈值）
DEFAULT_AGENTSCOPE_TOOL_RESULT_LIMIT = 65_536
AGENTSCOPE_TOOL_RESULT_LIMIT_KEY = "agentscope_tool_result_limit"
AGENTSCOPE_TOOL_RESULT_LIMIT_MIN = 1_000
AGENTSCOPE_TOOL_RESULT_LIMIT_MAX = 1_000_000

DEFAULTS: Dict[str, int] = {
    "display": DEFAULT_DISPLAY_MAX_CHARS,
    "plain": DEFAULT_PLAIN_MAX_CHARS,
    "catalog": DEFAULT_CATALOG_MAX_CHARS,
    "total": DEFAULT_TOTAL_MAX_CHARS,
}


def _coerce_limit(raw: Any, default: int) -> int:
    """把配置值转成合理整数。

    非数字（如 "4k"）回落默认值；数字但越界则**收窄到边界**而不是悄悄换成默认值——
    「填 100 得到 200」是可预测的，「填 100 得到 4000」会让管理员以为配置坏了。
    """
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(_MIN_LIMIT, min(value, _MAX_LIMIT))


async def load_tool_result_limits() -> Dict[str, int]:
    """读取四项上限。任何异常都回落默认值，绝不向上抛。

    走 ``ConfigService.get_many``（Redis 缓存），一轮对话只需读一次。
    """
    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get_many(
            {
                DISPLAY_MAX_KEY: str(DEFAULT_DISPLAY_MAX_CHARS),
                PLAIN_MAX_KEY: str(DEFAULT_PLAIN_MAX_CHARS),
                CATALOG_MAX_KEY: str(DEFAULT_CATALOG_MAX_CHARS),
                TOTAL_MAX_KEY: str(DEFAULT_TOTAL_MAX_CHARS),
            }
        )
    except Exception:  # noqa: BLE001 - 配置读不到不能影响对话
        return dict(DEFAULTS)
    if not isinstance(raw, dict):
        return dict(DEFAULTS)
    limits = {
        "display": _coerce_limit(raw.get(DISPLAY_MAX_KEY), DEFAULT_DISPLAY_MAX_CHARS),
        "plain": _coerce_limit(raw.get(PLAIN_MAX_KEY), DEFAULT_PLAIN_MAX_CHARS),
        "catalog": _coerce_limit(raw.get(CATALOG_MAX_KEY), DEFAULT_CATALOG_MAX_CHARS),
        "total": _coerce_limit(raw.get(TOTAL_MAX_KEY), DEFAULT_TOTAL_MAX_CHARS),
    }
    # 单条预算不得超过合计预算，否则单条裁完还是会被总闸门二次硬切
    limits["plain"] = min(limits["plain"], limits["total"])
    limits["catalog"] = min(limits["catalog"], limits["total"])
    return limits


async def load_tool_result_hard_max_chars() -> int:
    """读取平台侧工具结果的绝对上限（字符）。

    走 ConfigService 缓存；异常或非数字回落默认值，数字越界收窄到边界，
    与 ``load_tool_result_limits`` 的容错语义保持一致。
    """
    try:
        from app.services.config_service import ConfigService

        raw = await asyncio.wait_for(
            ConfigService.get(HARD_MAX_KEY, str(DEFAULT_HARD_MAX_CHARS)),
            timeout=HARD_MAX_LOAD_TIMEOUT_SECONDS,
        )
    except Exception:  # noqa: BLE001 - 配置读不到或超时不能影响对话
        return DEFAULT_HARD_MAX_CHARS
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_HARD_MAX_CHARS
    return max(HARD_MAX_MIN, min(value, HARD_MAX_MAX))


def coerce_agentscope_tool_result_limit(raw: Any) -> int:
    """把 AgentScope 的 token 阈值配置转成合理整数。

    非数字回落默认值，数字越界收窄到边界，与其它工具结果配置保持同一容错口径。
    """
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_AGENTSCOPE_TOOL_RESULT_LIMIT
    return max(
        AGENTSCOPE_TOOL_RESULT_LIMIT_MIN,
        min(value, AGENTSCOPE_TOOL_RESULT_LIMIT_MAX),
    )
