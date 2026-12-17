"""工具结果长度上限：可配 + 兜底 + 不变式。

历史实现把三套口径写死在代码里（展示 500、跨轮单条 800、清单型 3400、合计 4000），
线上出现「第二轮追问时模型看不到上一轮查询的完整结果」只能改代码发版。现在四项都读
系统配置页「上下文管理」分组，本文件锁住三件事：

1. 配置缺失/非法/越界时回落默认值，绝不把上限变成 0 或抛异常（否则整轮对话的工具结果全空）；
2. 单条预算不得大于合计预算（否则单条裁完又被总闸门二次硬切）；
3. ``build_final_tool_result_context`` 真的使用传入的上限，而不是继续读写死的数字。
"""

from __future__ import annotations

import pytest

from app.services.ai.runtime.agentscope.tool_result import build_final_tool_result_context
from app.services.ai.runtime.agentscope.tool_result_limits import (
    AGENTSCOPE_TOOL_RESULT_LIMIT_KEY,
    AGENTSCOPE_TOOL_RESULT_LIMIT_MAX,
    AGENTSCOPE_TOOL_RESULT_LIMIT_MIN,
    CATALOG_MAX_KEY,
    DEFAULT_AGENTSCOPE_TOOL_RESULT_LIMIT,
    DEFAULT_CATALOG_MAX_CHARS,
    DEFAULT_DISPLAY_MAX_CHARS,
    DEFAULT_HARD_MAX_CHARS,
    DEFAULT_PLAIN_MAX_CHARS,
    DEFAULT_TOTAL_MAX_CHARS,
    DISPLAY_MAX_KEY,
    HARD_MAX_KEY,
    HARD_MAX_MAX,
    HARD_MAX_MIN,
    PLAIN_MAX_KEY,
    TOTAL_MAX_KEY,
    coerce_agentscope_tool_result_limit,
    load_tool_result_hard_max_chars,
    load_tool_result_limits,
)

pytestmark = pytest.mark.no_infrastructure


def _install(monkeypatch, values: dict[str, str]) -> None:
    """把 ConfigService.get_many 换成「默认值 + 覆盖值」的假实现。

    ``load_tool_result_limits`` 在函数内 ``from app.services.config_service import ConfigService``，
    所以要 patch 模块属性而不是函数局部引用。
    """
    from app.services import config_service as config_module

    async def _get_many(defaults: dict[str, str]) -> dict[str, str]:
        merged = dict(defaults)
        merged.update(values)
        return merged

    monkeypatch.setattr(
        config_module, "ConfigService", type("FakeConfigService", (), {"get_many": staticmethod(_get_many)})
    )


def test_defaults_are_sane():
    """默认值本身要满足不变式：单条 ≤ 合计，清单 ≥ 普通。"""
    assert DEFAULT_PLAIN_MAX_CHARS <= DEFAULT_TOTAL_MAX_CHARS
    assert DEFAULT_CATALOG_MAX_CHARS <= DEFAULT_TOTAL_MAX_CHARS
    assert DEFAULT_CATALOG_MAX_CHARS >= DEFAULT_PLAIN_MAX_CHARS
    assert DEFAULT_DISPLAY_MAX_CHARS > 0


@pytest.mark.asyncio
async def test_reads_configured_values(monkeypatch):
    _install(
        monkeypatch,
        {
            DISPLAY_MAX_KEY: "1234",
            PLAIN_MAX_KEY: "2000",
            CATALOG_MAX_KEY: "3000",
            TOTAL_MAX_KEY: "9000",
        },
    )
    limits = await load_tool_result_limits()
    assert limits == {"display": 1234, "plain": 2000, "catalog": 3000, "total": 9000}


@pytest.mark.asyncio
async def test_non_numeric_values_fall_back_to_defaults(monkeypatch):
    """填成 "4k" 这种非数字要回落默认，而不是让工具结果变成空串。"""
    _install(
        monkeypatch,
        {
            DISPLAY_MAX_KEY: "4k",
            PLAIN_MAX_KEY: "三千",
            CATALOG_MAX_KEY: "",
            TOTAL_MAX_KEY: "32k",
        },
    )
    limits = await load_tool_result_limits()
    assert limits["display"] == DEFAULT_DISPLAY_MAX_CHARS
    assert limits["plain"] == DEFAULT_PLAIN_MAX_CHARS
    assert limits["catalog"] == DEFAULT_CATALOG_MAX_CHARS
    assert limits["total"] == DEFAULT_TOTAL_MAX_CHARS


@pytest.mark.asyncio
async def test_out_of_range_values_are_clamped_not_reset(monkeypatch):
    """数字越界要收窄到边界：``0``/负数不能把结果变成空串，超大值不能撑爆上下文。

    刻意不回落默认值——管理员填了 100 却拿到 8000，比「收到 200」更像配置坏了。
    """
    _install(
        monkeypatch,
        {
            PLAIN_MAX_KEY: "0",
            CATALOG_MAX_KEY: "-100",
            TOTAL_MAX_KEY: "999999999",
            DISPLAY_MAX_KEY: "1",
        },
    )
    limits = await load_tool_result_limits()
    assert limits["plain"] == 200
    assert limits["catalog"] == 200
    assert limits["total"] == 320_000
    assert limits["display"] == 200


@pytest.mark.asyncio
async def test_single_budget_never_exceeds_total(monkeypatch):
    """配置成"单条 60000、合计 5000"时，单条要收窄到合计，否则单条裁完仍被总闸门硬切。"""
    _install(
        monkeypatch,
        {PLAIN_MAX_KEY: "60000", CATALOG_MAX_KEY: "60000", TOTAL_MAX_KEY: "5000"},
    )
    limits = await load_tool_result_limits()
    assert limits["plain"] <= limits["total"]
    assert limits["catalog"] <= limits["total"]


@pytest.mark.asyncio
async def test_config_failure_returns_defaults(monkeypatch):
    """配置服务抛错不能让对话失败。"""
    from app.services import config_service as config_module

    async def _boom(_defaults):
        raise RuntimeError("redis down")

    monkeypatch.setattr(
        config_module, "ConfigService", type("BoomConfigService", (), {"get_many": staticmethod(_boom)})
    )
    limits = await load_tool_result_limits()
    assert limits["total"] == DEFAULT_TOTAL_MAX_CHARS


def test_plain_budget_is_applied_to_context_text():
    """普通工具结果按传入的 plain 预算截断（不再吃写死的 800）。"""
    meta = {
        "tool_names": {"c1": "exec_command"},
        "tool_args_text": {"c1": "{}"},
        "tool_outputs": {"c1": "x" * 3000},
        "tool_data": {},
        "tool_result_states": {"c1": "success"},
    }
    narrow = build_final_tool_result_context(meta, plain_max_chars=800, max_total_chars=8000)
    wide = build_final_tool_result_context(meta, plain_max_chars=8000, max_total_chars=8000)
    assert "… [输出已截断]" in narrow
    assert "… [输出已截断]" not in wide
    assert len(wide) > len(narrow)


def _install_hard_max(monkeypatch, *, value: str | None = None, raise_error: bool = False) -> None:
    """把 ConfigService.get 换成返回值可控的假实现（硬上限读取走它）。"""
    from app.services import config_service as config_module

    async def _get(key: str, default: str | None = None) -> str | None:
        if key != HARD_MAX_KEY:
            return default
        if raise_error:
            raise RuntimeError("config unavailable")
        return default if value is None else value

    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type("FakeConfigService", (), {"get": staticmethod(_get)}),
    )


def test_hard_max_defaults_and_bounds():
    assert DEFAULT_HARD_MAX_CHARS == 1_000_000
    assert HARD_MAX_MIN == 200
    assert HARD_MAX_MAX == 10_000_000
    assert HARD_MAX_KEY == "tool_result_hard_max_chars"


@pytest.mark.asyncio
async def test_hard_max_reads_configured_value(monkeypatch):
    _install_hard_max(monkeypatch, value="123456")
    assert await load_tool_result_hard_max_chars() == 123456


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0", 200), ("999999999", 10_000_000), ("4k", DEFAULT_HARD_MAX_CHARS)],
)
async def test_hard_max_clamps_or_falls_back(monkeypatch, raw, expected):
    _install_hard_max(monkeypatch, value=raw)
    assert await load_tool_result_hard_max_chars() == expected


@pytest.mark.asyncio
async def test_hard_max_read_failure_falls_back_to_default(monkeypatch):
    _install_hard_max(monkeypatch, raise_error=True)
    assert await load_tool_result_hard_max_chars() == DEFAULT_HARD_MAX_CHARS


@pytest.mark.asyncio
async def test_hard_max_read_timeout_falls_back_to_default(monkeypatch):
    """#5 回归：配置读取卡死时必须在短超时内回落默认值，不得拖住工具返回。"""
    import asyncio
    from app.services import config_service as config_module
    from app.services.ai.runtime.agentscope import tool_result_limits as limits_module

    async def _slow_get(key: str, default: str | None = None) -> str | None:
        await asyncio.sleep(5)
        return "200"

    monkeypatch.setattr(limits_module, "HARD_MAX_LOAD_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type("SlowConfigService", (), {"get": staticmethod(_slow_get)}),
    )
    assert await load_tool_result_hard_max_chars() == DEFAULT_HARD_MAX_CHARS


@pytest.mark.asyncio
async def test_hard_max_missing_value_falls_back_to_default(monkeypatch):
    _install_hard_max(monkeypatch, value=None)
    assert await load_tool_result_hard_max_chars() == DEFAULT_HARD_MAX_CHARS


def test_hard_max_config_validation_uses_hard_bounds():
    from app.services.config_service import validate_config_update

    with pytest.raises(ValueError):
        validate_config_update(HARD_MAX_KEY, "100")
    with pytest.raises(ValueError):
        validate_config_update(HARD_MAX_KEY, "999999999")
    validate_config_update(HARD_MAX_KEY, "200")
    validate_config_update(HARD_MAX_KEY, "10000000")
    validate_config_update(HARD_MAX_KEY, "1000000")


def test_agentscope_tool_result_limit_defaults_and_bounds():
    assert DEFAULT_AGENTSCOPE_TOOL_RESULT_LIMIT == 65_536
    assert AGENTSCOPE_TOOL_RESULT_LIMIT_KEY == "agentscope_tool_result_limit"
    assert AGENTSCOPE_TOOL_RESULT_LIMIT_MIN == 1_000
    assert AGENTSCOPE_TOOL_RESULT_LIMIT_MAX == 1_000_000


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("65536", 65_536),
        ("0", 1_000),
        ("999999999", 1_000_000),
        ("4k", 65_536),
        (None, 65_536),
    ],
)
def test_agentscope_tool_result_limit_coerces_inputs(raw, expected):
    assert coerce_agentscope_tool_result_limit(raw) == expected


def test_agentscope_tool_result_limit_config_validation_uses_bounds():
    from app.services.config_service import validate_config_update

    with pytest.raises(ValueError):
        validate_config_update(AGENTSCOPE_TOOL_RESULT_LIMIT_KEY, "999")
    with pytest.raises(ValueError):
        validate_config_update(AGENTSCOPE_TOOL_RESULT_LIMIT_KEY, "1000001")
    validate_config_update(AGENTSCOPE_TOOL_RESULT_LIMIT_KEY, "1000")
    validate_config_update(AGENTSCOPE_TOOL_RESULT_LIMIT_KEY, "1000000")


@pytest.mark.asyncio
async def test_context_config_clamps_agentscope_tool_result_limit(monkeypatch):
    from app.services.ai.runtime.agentscope import agent_runtime as agent_runtime_module
    from app.services import config_service as config_module

    async def _get_many(defaults):
        merged = dict(defaults)
        merged["agentscope_tool_result_limit"] = "999999999"
        return merged

    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type(
            "FakeConfigService",
            (),
            {"get_many": staticmethod(_get_many)},
        ),
    )

    cfg = await agent_runtime_module.load_context_config()
    assert cfg.tool_result_limit == AGENTSCOPE_TOOL_RESULT_LIMIT_MAX
