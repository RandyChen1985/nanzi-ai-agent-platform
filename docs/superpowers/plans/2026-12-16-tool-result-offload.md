# 平台工具结果改由框架卸载（方案 A）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 去掉平台包装工具结果在 64Ki 字符处的硬截断，只保留可配的字符绝对上限，让 AgentScope 按 token 卸载超长结果到工作区文件。

**Architecture:** `_format_runtime_tool_result` 改为 async，读取系统配置 `tool_result_hard_max_chars`（默认 1,000,000，走 ConfigService 缓存）后只按字符兜底；正常超长交给 AgentScope 现有 `_split_tool_result_for_compression`。前端在既有系统配置页和 `configSchema.ts` 注册字段；新增 MySQL / PostgreSQL 迁移。

**Tech Stack:** Python 3.11 / AgentScope / pytest / Vue 3 + TypeScript / MySQL & PostgreSQL SQL migrations。

**关联规格：** [`2026-12-16-tool-result-offload-design.md`](../specs/2026-12-16-tool-result-offload-design.md)

**仓库约定：** Agent 不执行 `git commit`、不运行 `./dev.sh`、不跑全量测试；每个任务完成后只跑本任务相关测试。

> **执行记录（2026-12-16）：** 已按本计划实施。执行中依据审查补充两点：原生工具显式失败结果保持既有 64Ki 上限（`max_len=DEFAULT_TOOL_OUTPUT_MAX_LEN`）；新增 `tests/ai/runtime/test_tool_result_offload_integration.py` 作为 AgentScope 卸载集成验证。随后按用户反馈将配置页的标题、预设、范围与默认值改用 k 表达，并在说明里区分平台字符兜底上限与 AgentScope 的 65536 token 阈值。之后再按用户追加需求，把 `agentscope_tool_result_limit` 纳入系统配置（默认 64k、范围 1k~1000k，合并写入迁移 V236/V134），排在 `tool_result_hard_max_chars` 前面；分区常驻 hint 与字段说明解释“平台字符兜底在前、AgentScope token 判定在后”的实际顺序（详见规格 §10）。

---

## 0. 已核实事实

| 事实 | 证据位置 |
| --- | --- |
| 平台包装工具当前统一经过 `_format_runtime_tool_result`，内部 `truncate_for_context(text)` 默认 64Ki 字符（65536） | `app/services/ai/runtime/agentscope/tools.py:91-100`、`app/services/ai/runtime/agentscope/stream_reconcile.py:10-14,91-96` |
| 该函数只有三个调用点：RuntimeTool 普通返回、RuntimeTool 流式最终片、原生工具错误片；三者都在 async 上下文 | `tools.py:1169`、`tools.py:1302`、`tools.py:1716` |
| AgentScope 对**所有**工具结果统一在 `_acting` 之后调用 `_split_tool_result_for_compression`，按 token 数判断（`ContextConfig.tool_result_limit`）并交给 offloader | `.venv/lib/python3.11/site-packages/agentscope/agent/_agent.py:2637-2664,3071-3223` |
| 平台给 AgentScope 的 token 阈值默认 65536，读 `agentscope_tool_result_limit`；offloader 在 assistant runner / ChatBI builder 已接好 | `app/services/ai/runtime/agentscope/agent_runtime.py:224-258`、`app/services/ai/runners/assistant_agent_runner.py:2996`、`app/services/ai/runners/chatbi/agent_builder.py:160` |
| 现有四项工具结果上限（展示 / 普通单条 / 清单单条 / 合计）走 `TOOL_RESULT_LIMIT_KEYS` + `_tool_result_limit_bounds()` 校验，范围 200–320000 | `app/services/config_service.py:140-209` |
| 系统配置页注册点：分区与标题元数据在 configSchema.ts；长说明、短说明、常用档位、排序、模板范围提示在 SystemConfig.vue | `frontend/src/constants/configSchema.ts:72-75,149-157`；`frontend/src/views/SystemConfig.vue:3959-3992,4737-4760,4797-4800,4988-4992,9130-9160` |
| 最近迁移版本：MySQL `V235`、PostgreSQL `V133`；新迁移用 `V236` / `V134` | `db-prod/`、`db-prod-pg/` |
| 现有测试断言 RuntimeTool 在 64Ki 截断 | `tests/ai/runtime/test_agentscope_tool_evidence.py:256-303` |

## 1. 文件结构

| 文件 | 职责 | 动作 |
| --- | --- | --- |
| `app/services/ai/runtime/agentscope/tool_result_limits.py` | 新增硬上限常量、边界与异步读取函数 | 修改 |
| `app/services/config_service.py` | 新键纳入保存校验并复用边界定义 | 修改 |
| `app/services/ai/runtime/agentscope/tools.py` | 格式化改 async、按硬上限截断、记录超限日志 | 修改 |
| `app/services/ai/runtime/agentscope/stream_reconcile.py` | 更新 `DEFAULT_TOOL_OUTPUT_MAX_LEN` 的口径注释 | 注释 |
| `app/services/ai/runtime/agentscope/agent_runtime.py` | 更新 token 阈值与平台上限关系的注释 | 注释 |
| `frontend/src/constants/configSchema.ts` | 登记新键的分区、标题与默认值 | 修改 |
| `frontend/src/views/SystemConfig.vue` | 长/短说明、档位、范围提示、排序 | 修改 |
| `db-prod/V236-add-tool-result-hard-max.sql` | MySQL 种子配置 | 新增 |
| `db-prod-pg/V134-add-tool-result-hard-max.sql` | PostgreSQL 种子配置 | 新增 |
| `tests/ai/runtime/test_tool_result_limits.py` | 硬上限读取、收窄、回落与保存校验测试 | 修改 |
| `tests/ai/runtime/test_agentscope_tool_evidence.py` | RuntimeTool 截断行为测试改为新口径 | 修改 |
| `tests/frontend/test_tool_output_display_limits_contract.py` | 配置页 / schema / 迁移契约测试 | 修改 |
| `tests/CHECKLIST.md` | 记录改动与验证结果 | 修改 |

## 2. 实施任务

### Task 1: 硬上限配置读取与保存校验

**Files:**
- Modify: `app/services/ai/runtime/agentscope/tool_result_limits.py`
- Modify: `app/services/config_service.py`
- Test: `tests/ai/runtime/test_tool_result_limits.py`

- [x] **Step 1: 写失败测试**

在 `tests/ai/runtime/test_tool_result_limits.py` 的 import 块中加入新符号：

```python
    DEFAULT_HARD_MAX_CHARS,
    HARD_MAX_KEY,
    HARD_MAX_MAX,
    HARD_MAX_MIN,
    load_tool_result_hard_max_chars,
```

在文件末尾追加：

```python
def _install_hard_max(monkeypatch, *, value: str | None = None, raise_error: bool = False) -> None:
    """把 ConfigService.get 换成返回值可控的假实现（硬上限读取走它）。"""
    from app.services import config_service as config_module

    async def _get(key: str, default: str | None = None) -> str | None:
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


def test_hard_max_config_validation_uses_hard_bounds():
    from app.services.config_service import validate_config_update

    with pytest.raises(ValueError):
        validate_config_update(HARD_MAX_KEY, "100")
    with pytest.raises(ValueError):
        validate_config_update(HARD_MAX_KEY, "999999999")
    validate_config_update(HARD_MAX_KEY, "1000000")
```

- [x] **Step 2: 运行测试，确认失败**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_tool_result_limits.py -q`
Expected: collection error / `ImportError: cannot import name 'DEFAULT_HARD_MAX_CHARS'`（功能尚不存在）。

- [x] **Step 3: 实现常量、读取函数与配置校验**

在 `tool_result_limits.py` 的 `_MIN_LIMIT` / `_MAX_LIMIT` 定义之后加入：

```python
#: 平台侧单个工具结果的绝对上限：只用于兜底防超大返回撑爆内存。
#: 正常超长交给 AgentScope 的 ``tool_result_limit`` 按 token 卸载到工作区文件。
DEFAULT_HARD_MAX_CHARS = 1_000_000
HARD_MAX_KEY = "tool_result_hard_max_chars"
HARD_MAX_MIN = _MIN_LIMIT
HARD_MAX_MAX = 10_000_000
```

在文件末尾加入读取函数：

```python
async def load_tool_result_hard_max_chars() -> int:
    """读取平台侧工具结果的绝对上限（字符）。

    走 ConfigService 缓存；异常或非数字回落默认值，数字越界收窄到边界，
    与 ``load_tool_result_limits`` 的容错语义保持一致。
    """
    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get(HARD_MAX_KEY, str(DEFAULT_HARD_MAX_CHARS))
    except Exception:  # noqa: BLE001 - 配置读不到不能影响对话
        return DEFAULT_HARD_MAX_CHARS
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_HARD_MAX_CHARS
    return max(HARD_MAX_MIN, min(value, HARD_MAX_MAX))
```

在 `config_service.py` 中：

1. 注释与集合改为五项，加入新键：

```python
#: 工具结果长度相关的配置键（系统配置 → 上下文管理）
TOOL_RESULT_LIMIT_KEYS = frozenset(
    {
        "tool_log_display_max_chars",
        "tool_run_text_plain_max_chars",
        "tool_run_text_catalog_max_chars",
        "tool_run_text_total_max_chars",
        "tool_result_hard_max_chars",
    }
)
```

2. 边界函数按 key 分流：

```python
def _tool_result_limit_bounds(key: str) -> tuple[int, int]:
    """边界值只有一处定义（运行时模块），配置校验与运行期收窄必须同口径。"""
    from app.services.ai.runtime.agentscope import tool_result_limits as limits

    if key == limits.HARD_MAX_KEY:
        return limits.HARD_MAX_MIN, limits.HARD_MAX_MAX
    return limits.LIMIT_MIN, limits.LIMIT_MAX
```

3. 保存校验调用改为传 key：

```python
        low, high = _tool_result_limit_bounds(key)
```

- [x] **Step 4: 运行测试，确认通过**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_tool_result_limits.py -q`
Expected: 全部通过（含本次新增用例）。

### Task 2: 运行时工具结果格式化改走硬上限

**Files:**
- Modify: `app/services/ai/runtime/agentscope/tools.py`
- Test: `tests/ai/runtime/test_agentscope_tool_evidence.py`

- [x] **Step 1: 改写失败测试**

在 `tests/ai/runtime/test_agentscope_tool_evidence.py` 的 `_noop` 之后加入辅助函数：

```python
def _install_hard_max(monkeypatch, raw: str) -> None:
    from app.services import config_service as config_module

    async def _get(key: str, default: str | None = None) -> str | None:
        return raw if key == "tool_result_hard_max_chars" else default

    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type("FakeConfigService", (), {"get": staticmethod(_get)}),
    )
```

把 `test_runtime_tool_truncates_oversized_result_with_marker` 与
`test_runtime_tool_keeps_result_at_upper_bound_intact` 两个测试整体替换为：

```python
@pytest.mark.asyncio
async def test_runtime_tool_keeps_result_over_old_64k_limit_intact(monkeypatch):
    """旧的 64Ki 字符硬截断已移除：更大的结果完整交给 AgentScope 判断是否卸载。"""
    _install_hard_max(monkeypatch, "1000000")
    payload = "x" * (64 * 1024 + 1000)

    async def invoke(**_kwargs):
        return {"payload": payload}

    spec = RuntimeToolSpec(
        name="mcp-over-old-limit",
        description="over old limit",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert "… [输出已截断]" not in text
    assert json.loads(text)["payload"] == payload


@pytest.mark.asyncio
async def test_runtime_tool_truncates_only_at_configured_hard_max(monkeypatch):
    _install_hard_max(monkeypatch, "200")

    async def invoke(**_kwargs):
        return "x" * 500

    spec = RuntimeToolSpec(
        name="mcp-over-hard-max",
        description="over hard max",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert "… [输出已截断]" in text
    assert len(text) <= 200 + len("\n… [输出已截断]")


@pytest.mark.asyncio
async def test_runtime_tool_keeps_result_at_hard_max_intact(monkeypatch):
    _install_hard_max(monkeypatch, "200")
    payload = "x" * 200

    async def invoke(**_kwargs):
        return payload

    spec = RuntimeToolSpec(
        name="mcp-at-hard-max",
        description="at hard max",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert "… [输出已截断]" not in text
    assert text == payload
```

- [x] **Step 2: 运行测试，确认失败**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_agentscope_tool_evidence.py -q`
Expected: 新用例失败——当前仍按 64Ki 字符截断，`test_runtime_tool_keeps_result_over_old_64k_limit_intact` 断言不成立。

- [x] **Step 3: 实现 async 格式化与硬上限**

在 `tools.py` 顶部加入 import：

```python
from app.services.ai.runtime.agentscope.tool_result_limits import (
    load_tool_result_hard_max_chars,
)
```

把 `_format_runtime_tool_result` 改为：

```python
async def _format_runtime_tool_result(result: Any, *, tool_name: str = "") -> str:
    """将工具结果转换为模型可读文本；平台只在可配的绝对上限处按字符截断。

    正常超长交给 AgentScope 的 tool_result_limit 按 token 卸载到工作区文件。
    """
    if isinstance(result, str):
        text = result
    else:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(result)
    hard_max = await load_tool_result_hard_max_chars()
    if len(text) > hard_max:
        logger.warning(
            "[RuntimeTool] 工具结果超过平台绝对上限，已截断: tool=%s, %d -> %d 字符",
            tool_name or "-",
            len(text),
            hard_max,
        )
    return truncate_for_context(text, max_len=hard_max)
```

三个调用点改为 await，并传入工具名：

```python
                content=[
                    TextBlock(
                        text=await _format_runtime_tool_result(
                            clean_result, tool_name=self.name
                        )
                    )
                ],
```

```python
            result_text = (
                await _format_runtime_tool_result(result, tool_name=self.name)
                if has_result
                else ""
            )
            yield ToolChunk(
                content=[TextBlock(text=result_text)],
                state=ToolResultState.SUCCESS if result_ok else ToolResultState.ERROR,
                is_last=True,
                metadata=_tool_chunk_metadata(call_id, image_usage),
            )
```

（原 `_stream_runtime_result` 中三行 `yield ToolChunk(content=[TextBlock(text=... if has_result else "")],...)` 用上面的 `result_text` 变量替换。）

```python
            return self._native_error_chunk(
                await _format_runtime_tool_result(result, tool_name=self.name),
                call_id=call_id,
            )
```

- [x] **Step 4: 运行测试，确认通过**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_agentscope_tool_evidence.py -q`
Expected: 全部通过。

- [x] **Step 5: 回归直接相关的运行时测试**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_agentscope_tooling.py tests/ai/runtime/test_agentscope_parallel_tool.py tests/ai/runtime/test_session_permission_grants.py tests/ai/grounding/test_tool_result_envelope.py tests/test_image_usage_telemetry.py -q`
Expected: 全部通过（这些文件都直接调用 RuntimeTool 包装层）。

### Task 3: 系统配置页注册与说明

**Files:**
- Modify: `frontend/src/constants/configSchema.ts`
- Modify: `frontend/src/views/SystemConfig.vue`
- Test: `tests/frontend/test_tool_output_display_limits_contract.py`

- [x] **Step 1: 写失败契约测试**

在 `tests/frontend/test_tool_output_display_limits_contract.py` 末尾追加：

```python
HARD_MAX_KEY = "tool_result_hard_max_chars"
CONFIG_SCHEMA = ROOT / "frontend" / "src" / "constants" / "configSchema.ts"


def test_hard_max_config_is_wired_into_schema_and_page():
    """新区必须登记到「工具结果配额」分区，并有标题、说明与专属范围。"""
    schema = _read(CONFIG_SCHEMA)
    assert f"'{HARD_MAX_KEY}'" in schema
    assert "工具结果绝对上限" in schema
    page = _read(SYSTEM_CONFIG)
    assert HARD_MAX_KEY in page
    assert f"{HARD_MAX_KEY}: [" in page
    assert "200 ~ 10000000" in page
    assert "工作区文件" in page
```

- [x] **Step 2: 运行测试，确认失败**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_tool_output_display_limits_contract.py -q`
Expected: 新用例失败（schema 与页面尚无该键）。

- [x] **Step 3: 在 configSchema.ts 登记**

`CONFIG_SECTIONS` 的 `agent_context` 中，把「工具结果配额」分区改为：

```ts
    { id: '工具结果配额', title: '工具结果配额', sub: '工具结果保留长度（展示 / 带进下一轮 / 平台兜底），不是模型能力上限', items: ['tool_log_display_max_chars', 'tool_run_text_plain_max_chars', 'tool_run_text_catalog_max_chars', 'tool_run_text_total_max_chars', 'tool_result_hard_max_chars'] },
```

`CONFIG_ITEM_META` 中在 `tool_run_text_total_max_chars` 后加入：

```ts
  'tool_result_hard_max_chars': { title: '工具结果绝对上限', default: '1000000' },
```

- [x] **Step 4: 在 SystemConfig.vue 补说明、档位、范围与排序**

1. `configDescriptions`（长说明）中，`tool_run_text_total_max_chars` 项后加入：

```ts
    'tool_result_hard_max_chars': `【平台侧的工具结果绝对上限】
单个工具结果进入模型上下文前，平台最多保留多少字符，默认 1000000（100 万）。

* 这是平台的兜底闸门，只防 MCP / 接口异常大的返回撑爆内存；正常情况下不会触发。
* 真正决定「模型看到多少」的是 AgentScope 的卸载机制：单条工具结果超过 65536 token 时，保留前段并把尾部写入工作区文件，上下文里给出文件路径，模型可以再读取。
* 超过这个绝对上限时，平台直接保留开头并标「输出已截断」，剩余部分不会写文件。
* 调小（如 100000）：更容易触发平台截断、尾部丢失；一般不建议低于默认值。
* 调大：可容纳更大的工具返回，但异常大结果在框架处理前占用的内存/状态也更大（事件流也会携带全文）。
* 有效范围 200 ~ 10000000，只填正整数。`,
```

2. `configShortDescriptions` 中，`tool_run_text_total_max_chars` 后加入：

```ts
  tool_result_hard_max_chars: '平台侧单个工具结果的绝对上限（字符），仅兜底防超大返回；正常超长由框架按 token 卸载到工作区文件。',
```

3. `TOOL_LIMIT_PRESETS` 中，`tool_run_text_total_max_chars` 后加入：

```ts
  tool_result_hard_max_chars: [
    { label: '262144 字', value: '262144' },
    { label: '1000000 字 (推荐)', value: '1000000' },
    { label: '2000000 字', value: '2000000' },
  ],
```

4. 在 `TOOL_LIMIT_PRESETS` 定义后加入范围配置与读取函数：

```ts
const TOOL_LIMIT_RANGES: Record<string, string> = {
  tool_result_hard_max_chars: '200 ~ 10000000',
}
const toolLimitRangeText = (key: string): string => TOOL_LIMIT_RANGES[key] || '200 ~ 320000'
```

5. `category === 'agent_context'` 的 `order` 数组末尾加入 `'tool_result_hard_max_chars'`。

6. 模板中 `TOOL_LIMIT_PRESETS` 分支的范围提示由写死改为函数调用：

```html
只填正整数（单位：字符），有效范围 <span class="font-mono">{{ toolLimitRangeText(item.key) }}</span>，留空或超出范围无法保存。
```

- [x] **Step 5: 运行契约测试，确认通过**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_tool_output_display_limits_contract.py tests/frontend/test_system_config_section_render_contract.py -q`
Expected: 全部通过（同时确认新键有标题且分区不重复）。

### Task 4: MySQL / PostgreSQL 迁移

**Files:**
- Create: `db-prod/V236-add-tool-result-hard-max.sql`
- Create: `db-prod-pg/V134-add-tool-result-hard-max.sql`
- Test: `tests/frontend/test_tool_output_display_limits_contract.py`

- [x] **Step 1: 写失败测试**

在 `tests/frontend/test_tool_output_display_limits_contract.py` 末尾追加：

```python
HARD_MAX_MYSQL = ROOT / "db-prod" / "V236-add-tool-result-hard-max.sql"
HARD_MAX_PG = ROOT / "db-prod-pg" / "V134-add-tool-result-hard-max.sql"


@pytest.mark.parametrize("migration", [HARD_MAX_MYSQL, HARD_MAX_PG])
def test_hard_max_migrations_seed_key(migration: Path):
    sql = _read(migration)
    assert HARD_MAX_KEY in sql
    assert "1000000" in sql
```

- [x] **Step 2: 运行测试，确认失败**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_tool_output_display_limits_contract.py -q`
Expected: 新迁移用例因文件不存在失败。

- [x] **Step 3: 创建两个迁移文件**

`db-prod/V236-add-tool-result-hard-max.sql`：

```sql
-- V236: 新增「工具结果绝对上限」配置（agent_context 分组）
--
-- 背景：平台此前在 64Ki 字符处直接截断平台包装工具的结果（MCP / API / 脚本 / 内置），
-- 尾部丢弃且无副本，AgentScope 的卸载机制永远看不到超限内容。现在平台只保留
-- 防内存爆的绝对上限，正常超长交给 AgentScope 按 token 卸载到工作区文件。
-- 默认 1000000 字符；已有值不覆盖。

INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
('tool_result_hard_max_chars', '1000000', '平台侧单个工具结果的绝对上限（字符），仅兜底防超大返回；正常超长由 AgentScope 按 token 卸载到工作区文件（默认 1000000）', 'agent_context', 0);
```

`db-prod-pg/V134-add-tool-result-hard-max.sql`：

```sql
-- V134: 新增「工具结果绝对上限」配置（agent_context 分组）
--
-- 与 MySQL V236 迁移链保持一致。背景：平台此前在 64Ki 字符处直接截断平台包装
-- 工具的结果，尾部丢弃且无副本；现在平台只保留防内存爆的绝对上限，正常超长
-- 交给 AgentScope 按 token 卸载到工作区文件。默认 1000000 字符；已有值不覆盖。

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
    ('tool_result_hard_max_chars', '1000000', '平台侧单个工具结果的绝对上限（字符），仅兜底防超大返回；正常超长由 AgentScope 按 token 卸载到工作区文件（默认 1000000）', 'agent_context', FALSE)
ON CONFLICT ("key") DO NOTHING;
```

- [x] **Step 4: 运行契约测试，确认通过**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_tool_output_display_limits_contract.py -q`
Expected: 全部通过。

### Task 5: 注释口径、测试清单与总回归

**Files:**
- Modify: `app/services/ai/runtime/agentscope/stream_reconcile.py`
- Modify: `app/services/ai/runtime/agentscope/agent_runtime.py`
- Modify: `tests/CHECKLIST.md`

- [x] **Step 1: 更新两处注释口径**

`stream_reconcile.py` 顶部 `DEFAULT_TOOL_OUTPUT_MAX_LEN` 的注释改为说明：这是
`truncate_for_context` 的默认上限（仍供历史摘要等其它调用方）；运行时工具结果已改用
`tool_result_hard_max_chars` 并交给 AgentScope 卸载。

`agent_runtime.py` 中 `agentscope_tool_result_limit` 的注释改为说明：平台侧不再在
64Ki 字符处预截断工具结果，只保留可配绝对上限；超过 65536 token 由这里卸载。

- [x] **Step 2: 在 `tests/CHECKLIST.md` 顶部新增本次变更纪录**

按现有表格格式新增一个 Date 段，示例行（验证结果按实际运行填写）：

```markdown
## 2026-12-16 平台工具结果改由框架卸载（方案 A）

|---|---|---|---|---|
| 平台工具结果改由框架卸载：去掉 64Ki 硬截断，新增可配绝对上限 `tool_result_hard_max_chars`（默认 1,000,000） | 后端：`app/services/ai/runtime/agentscope/tools.py`、`app/services/ai/runtime/agentscope/tool_result_limits.py`、`app/services/config_service.py`；前端：`frontend/src/constants/configSchema.ts`、`frontend/src/views/SystemConfig.vue`；迁移：`db-prod/V236-add-tool-result-hard-max.sql`、`db-prod-pg/V134-add-tool-result-hard-max.sql`；测试：`tests/ai/runtime/test_tool_result_limits.py`、`tests/ai/runtime/test_agentscope_tool_evidence.py`、`tests/frontend/test_tool_output_display_limits_contract.py` | 平台不再在 64Ki 字符处硬截断，正常超长由 AgentScope 按 token 卸载到工作区文件；平台保留可配置的绝对上限兜底防内存爆。 | ✅ 定向测试通过（详见执行记录）；未跑全量、未执行 `./dev.sh` | 2026-12-16 |
```

- [x] **Step 3: 运行后端定向回归**

Run:
```bash
.venv/bin/python -m pytest \
  tests/ai/runtime/test_tool_result_limits.py \
  tests/ai/runtime/test_agentscope_tool_evidence.py \
  tests/ai/runtime/test_stream_reconcile.py \
  tests/ai/runtime/test_catalog_tool_context_truncation.py \
  tests/ai/runtime/test_agentscope_tooling.py \
  tests/ai/runtime/test_agentscope_parallel_tool.py \
  tests/ai/runtime/test_session_permission_grants.py \
  tests/ai/grounding/test_tool_result_envelope.py \
  tests/test_image_usage_telemetry.py \
  tests/services/ai/test_browser_events.py -q
```
Expected: 全部通过。

- [x] **Step 4: 运行前端定向契约与类型检查**

Run:
```bash
pytest --confcutdir=tests/frontend \
  tests/frontend/test_tool_output_display_limits_contract.py \
  tests/frontend/test_system_config_section_render_contract.py \
  tests/frontend/test_system_config_group_layout_contract.py -q
node tests/frontend/compile_vue_templates.cjs
cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b
```
Expected: 契约测试全通过、模板编译 0 problems、类型检查 exit 0。

- [x] **Step 5: 汇报**

汇报改动文件、验证命令与结果、未跑范围；按仓库约定不执行 `git commit`，并提醒用户自行重启/迁移。
