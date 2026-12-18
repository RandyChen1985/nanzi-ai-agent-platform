# 工具结果改由框架卸载：去掉 64Ki 字符硬截断，保留 1M 字符兜底（方案 A）

- 状态：已实现（2026-12-16），待应用迁移并重启后实机验证；含 §10 的后续补充
- 关联代码：`app/services/ai/runtime/agentscope/tools.py`、`app/services/ai/runtime/agentscope/tool_result_limits.py`、`app/services/ai/runtime/agentscope/agent_runtime.py`、`app/services/ai/runtime/agentscope/stream_reconcile.py`、`app/services/config_service.py`、`frontend/src/constants/configSchema.ts`、`frontend/src/views/SystemConfig.vue`、`db-prod/V236-add-tool-result-hard-max.sql`、`db-prod-pg/V134-add-tool-result-hard-max.sql`
- 相关框架实现：AgentScope `agent/_agent.py` 的 `_split_tool_result_for_compression`；不修改该实现

## 1. 背景

平台包装的工具（MCP、API、脚本、平台内置）返回的结果统一由
`_format_runtime_tool_result` 转成文本后交给 AgentScope。该函数当前固定调用
`truncate_for_context(text)`，默认上限是 64Ki 字符（65536），超过就直接保留头部、
丢弃尾部，只追加 `… [输出已截断]`，**没有任何副本**。

AgentScope 本身有工具结果卸载机制：单条工具结果超过 `tool_result_limit`
（当前 65536 token）时，保留前面的部分，把尾部交给 offloader 写入工作区文件，
并在上下文里附上文件路径提示，模型可以再读取。平台也早已给 AgentScope 接了
offloader（assistant runner 与 ChatBI 两条链路）。但平台在工具返回时先按
64Ki 字符截断，导致这套卸载机制对平台包装的工具永远看不到超限内容，
只有原生 AgentScope 工具（Read / Grep / Glob 等）能走到它。

结果就是：平台工具返回结果在 64Ki 字符处被直接丢弃尾部，无法通过卸载找回；
而框架自带的卸载能力只对原生工具生效。

## 2. 目标

1. 平台包装工具的结果超过 64Ki 字符时，不再由平台直接丢弃尾部，改由
   AgentScope 按 token 判断：未超过 token 阈值就完整进入上下文，超过则卸载到工作区文件。
2. 平台保留一个可配置的字符绝对上限，用于兜底防超大返回（例如 MCP 异常大返回）
   在进入框架前撑爆内存；默认 1,000,000 字符，只有超过它才由平台截断。
3. 展示上限、跨轮上下文上限、原生工具路径、其它 `truncate_for_context` 调用方保持现状。

## 3. 非目标

- 不修改 `agentscope_tool_result_limit` 的默认值（65536 token）。这会让进入上下文的
  体积比现在宽松（中文约 1.5 倍字符量、英文约 4 倍），本次先观察，后续再决定是否下调。
  （后续补充：该阈值已按 §10 接入系统配置，默认值仍为 65536 token，可以在页面调整。）
- 不修改各工具自身已有的上限：脚本工具 100KiB、数据 API 结果 2MiB、子代理委派结果
  64Ki 字符、技能读取 56,000 字符等。它们先于通用截断生效，本次不动。
- 不新增或修改 workspace offloader、文件读写接口，不自己实现落盘逻辑。
- 不修改展示上限 `tool_log_display_max_chars`（4000）与跨轮上限
  `tool_run_text_plain_max_chars` / `tool_run_text_catalog_max_chars` /
  `tool_run_text_total_max_chars`（8000 / 8000 / 32000）。
- 不修改 `truncate_for_context` 的默认值和其他调用方（历史摘录、技能预载等）。
- 不改原生工具的成功路径（本就不经过平台格式化）；其显式失败结果仍沿用既有
  64Ki 字符截断（`DEFAULT_TOOL_OUTPUT_MAX_LEN`），不随本次硬上限放大。
- 不调整事件流、`tool_outputs` 状态结构。

## 4. 设计

### 4.1 调用链

工具返回原始结果
→ 平台 `_format_runtime_tool_result`：转文本，仅在超过平台字符绝对上限时截断
→ AgentScope `_split_tool_result_for_compression`：按 token 数判断是否超过
  `tool_result_limit`（65536 token）
→ 未超限：完整进入消息；超限：保留前一段 + 尾部写入 workspace 文件 + 路径提示
→ 模型上下文 / 事件流 / 持久化。

### 4.2 平台侧

- `_format_runtime_tool_result` 改为 async，并支持显式 `max_len` 覆盖。它现有的三个
  调用点都在 async 上下文：
  - `AgentScopeRuntimeTool.__call__` 的普通返回、`_stream_runtime_result` 的最终 chunk：
    走可配硬上限；
  - `AgentScopeNativeApprovalTool.__call__` 的显式失败结果：保持既有 64Ki 字符上限
    （传 `max_len=DEFAULT_TOOL_OUTPUT_MAX_LEN`）；成功路径不经过平台格式化。
  工具结果转文本的逻辑（字符串原样、其它 `json.dumps(ensure_ascii=False, default=str)`）不变。
- 截断上限从配置读取：`ConfigService.get("tool_result_hard_max_chars", "1000000")`，
  走现有的 Redis 配置缓存；读取失败或非数字回落到默认值，数字越界时收窄到边界。
  之后调用 `truncate_for_context(text, max_len=hard_limit)`，保留现有的
  `\n… [输出已截断]` 提示。
- 平台包装工具这条路径不再使用 `stream_reconcile.DEFAULT_TOOL_OUTPUT_MAX_LEN`（64Ki）作为上限。
  该常量仍用于原生工具错误片、历史摘要、委派结果、技能预载等未改造路径，不改变它们的语义。
- 平台硬上限触发时记一条 WARNING 日志，带上工具名（调用点补充传入）、原始长度与
  截断后长度，便于观察该上限是否设得过大或过小。
- 不在平台侧引入任何落盘代码；正常超限由 AgentScope 的 offloader 处理。

### 4.3 新增配置项

新增系统配置项 `tool_result_hard_max_chars`：

| 属性 | 值 |
| --- | --- |
| 默认值 | `1000000` |
| 取值范围 | `200` – `10000000`（字符） |
| 分组 | `agent_context`（系统配置 → 上下文管理） |
| 说明 | 平台侧单个工具结果的字符兜底上限（默认 1000k）。只控制平台这一层的字符截断；其后 AgentScope 按 token 上限（默认 65536 token，可在页面上方单独配置）卸载到工作区文件，该 token 上限不由本项控制 |

- 配置校验：`config_service.validate_config_update` 增加该键，沿用现有四项的
  正整数校验规则（非整数拒绝保存、越界拒绝保存），边界定义放在 `tool_result_limits.py`，
  避免前端展示与运行时校验各写一份数字。
- 运行时读取：所有工具结果格式化都会读一次配置缓存；保存配置后，后续工具调用使用新值。
- 新增迁移：MySQL `db-prod/V236-add-tool-result-hard-max.sql`、PostgreSQL
  `db-prod-pg/V134-add-tool-result-hard-max.sql`，按既有写法插入一行；若配置已存在则不覆盖。
- 前端：在 `frontend/src/constants/configSchema.ts` 的 `agent_context` 分组「工具结果配额」
  分区里登记该键（含标题与默认值展示），并在 `frontend/src/views/SystemConfig.vue`
  补齐字段标签、详细说明、`TOOL_LIMIT_PRESETS` 档位、分组排序与专属的范围提示；
  沿用现有数值输入框与说明区，不新增组件或交互。常用档位、范围与默认值提示用 k 表达
  （256k / 1000k / 2000k、200 ~ 10000k），说明中明确区分平台字符上限与
  AgentScope 的 65536 token 阈值，避免被理解成同一个开关。

### 4.4 框架侧

- `agentscope_tool_result_limit` 默认值保持 65536 token；读取逻辑已按 §10 纳入系统配置，
  读不到时回落 65536，越界时收窄到 1000–1,000,000 token。
- 更新 `agent_runtime.py` 中「与平台 64Ki 字符对齐」的注释，避免与新的截断链矛盾；
  只改注释，不改配置值。
- offloader 已接在 assistant runner 与 ChatBI builder 上，本次不新增接线。
- 没有 workspace / 没有 offloader 的执行链路：AgentScope 仍按 token 阈值截断，
  并插入 `<<<TRUNCATED>>>` 提醒，但不会生成文件（与当前原生工具行为一致）。

### 4.5 展示与存储

- 时间线展示仍使用 `tool_log_display_max_chars`（默认 4000）单独截断，不受本次改动影响。
- `tool_outputs` 状态与事件流会累积未经过平台 64Ki 截断的文本，体积上限变为平台绝对上限
  （默认 1,000,000 字符）。本次不改结构，由绝对上限兜底。
- 历史落库原有 1MiB 保底截断、跨轮上下文原有 8000 / 8000 / 32000 上限不变。

## 5. 边界与错误处理

- 配置值非数字或读取异常：回落默认值 1,000,000，不向上抛错，不影响本轮对话。
- 配置值越界（如设为 100 或 99999999）：运行时收窄到边界 200 / 10,000,000；界面保存时直接拒绝。
- 结果长度正好等于硬上限：不截断。
- 平台硬上限小于 token 阈值对应内容量：平台先按字符截断（管理员主动收紧时的预期行为）。
- 多个大结果在同一轮累计撑满上下文：仍由 AgentScope 的上下文压缩机制处理，本次不改。

## 6. 风险与待观察

- **上下文体积与成本上升**：判断从 64Ki 字符改为 65536 token，实际进入上下文的内容更多，
  token 成本与首 token 延迟会上升。先观察线上工具结果长度分布与卸载触发情况，
  再决定是否下调 `agentscope_tool_result_limit`。
- **内存 / 状态体积**：单条工具结果在进入 AgentScope 前最多可到 1,000,000 字符，
  事件流与 `tool_outputs` 也会持有这份文本；平台绝对上限是主要保护，若实际不需要这么大，
  可下调配置。
- **落盘内容敏感**：卸载文件包含工具原始返回，可能含敏感信息，会落在用户工作区；
  与原生工具现有的卸载行为一致，沿用现有工作区权限与清理机制。
- **无 workspace 链路仍会丢尾部**：这些链路没有文件可落，框架只截断不落盘，
  与今天相比只是阈值从 64Ki 字符变成 65536 token。

## 7. 涉及文件与测试

后端：

- `app/services/ai/runtime/agentscope/tools.py`（格式化改 async、读硬上限）
- `app/services/ai/runtime/agentscope/tool_result_limits.py`（硬上限常量 / 读取 / 边界）
- `app/services/config_service.py`（校验新键）
- `app/services/ai/runtime/agentscope/agent_runtime.py`、`stream_reconcile.py`（注释口径）

前端：

- `frontend/src/constants/configSchema.ts`（分区登记与标题/默认值元数据）
- `frontend/src/views/SystemConfig.vue`（字段说明、档位、范围提示、分组顺序）

迁移：

- `db-prod/V236-add-tool-result-hard-max.sql`
- `db-prod-pg/V134-add-tool-result-hard-max.sql`

测试：

- 更新 `tests/ai/runtime/test_agentscope_tool_evidence.py` 中按 64Ki 截断的断言，
  改为验证「大于 64Ki 不再被平台截断」「大于硬上限才截断」；同时覆盖流式最终片与
  原生工具错误片（后者仍保持 64Ki）。
- 新增 `tests/ai/runtime/test_tool_result_offload_integration.py`：用 AgentScope Agent
  + FakeModel + fake offloader 验证平台 RuntimeTool 的 70,000 字符结果超过 token
  阈值时，尾部确实交给 offloader 且上下文带 `<<<TRUNCATED>>>` 与文件路径。
- 增补或更新 `tests/ai/runtime/test_tool_result_limits.py`：新键默认值、边界收窄、
  读取失败回落。
- 增补配置校验用例与 `tests/frontend/test_tool_output_display_limits_contract.py`：
  新字段出现在系统配置页、默认值与校验边界一致。
- 按仓库约定更新 `tests/CHECKLIST.md`。

## 8. 验收标准

1. 平台包装工具返回 100,000 字符的结果（token 数低于阈值）时，平台不再截断，
   模型上下文中可见完整内容且无 `… [输出已截断]`。
2. 单条工具结果超过 65536 token 时，AgentScope 保留前段并把尾部写入工作区文件，
   上下文带文件路径提醒，模型可读取。
3. 单条工具结果超过 `tool_result_hard_max_chars`（默认 1,000,000 字符）时，
   平台按字符截断并带既有截断提示。
4. 修改 `tool_result_hard_max_chars` 后，后续工具调用使用新上限。
5. 展示上限（4000）、跨轮上限（8000 / 8000 / 32000）、原生工具行为不变。
6. 本次改动运行相关定向测试通过；不跑全量。

## 9. 验证命令（实现时）

- 后端定向：`pytest tests/ai/runtime/test_agentscope_tool_evidence.py tests/ai/runtime/test_tool_result_limits.py tests/ai/runtime/test_tool_result_offload_integration.py` 以及新键相关的配置校验用例。
- 前端契约：`pytest --confcutdir=tests/frontend tests/frontend/test_tool_output_display_limits_contract.py`。
- 若改到前端 TS 类型/脚本再跑类型检查；否则不跑。
- 不执行后端全量、不执行前端全量。

## 10. 后续补充（2026-12-16，用户追加）

用户要求把 AgentScope 的 token 阈值也纳入系统配置，默认 64k（65536），排在
`tool_result_hard_max_chars` 前面，并让用户知道两者的配置关系。

### 10.1 配置化

- 新键 `agentscope_tool_result_limit`，分组 `agent_context`，默认 `65536`（页面显示 64k）。
- 边界为 1000–1,000,000 token（页面显示 1k ~ 1000k），只接受正整数；
  `config_service.validate_config_update` 按 token 单位给出错误文案。
- `agent_runtime.load_context_config` 改为从 ConfigService 读取，并用
  `coerce_agentscope_tool_result_limit` 做默认回落与越界收窄；默认值与边界集中在
  `tool_result_limits.py`。
- 迁移：合并写入 MySQL `V236-add-tool-result-hard-max.sql`、PG
  `V134-add-tool-result-hard-max.sql`，一个文件里两条幂等 INSERT，不再单独新增
  V237 / V135。注意：已执行过旧版 V236 / V134 的环境不会自动补新行，需要重跑合并后的
  迁移文件（幂等）或手动补一行 `agentscope_tool_result_limit`。
- 该阈值仍然只限制单条工具结果内联保留的 token 数，不是整段上下文上限；默认行为不变。

### 10.2 关系展示

- 页面顺序按用户要求把 `agentscope_tool_result_limit` 放在
  `tool_result_hard_max_chars` 前，但实际执行顺序相反：先平台字符兜底，再 AgentScope
  token 判定。两者单位不同、独立生效，提示里会直接写明。
- 在「工具结果配额」分区标题下增加常驻 `hint`：平台字符超限直接截断且不写文件；
  AgentScope token 超限才写工作区文件；页面一打开就能看到，不藏在可展开的长说明里。
- 字段标题带上归属：`AgentScope 单条工具结果 token 上限` 与
  `平台侧工具结果字符兜底上限`；两边长说明互相引用，并明确两者独立。
- token 项预设、范围、默认值用 k 表达（16k / 32k / 64k token、1k ~ 1000k、默认 64k）；
  输入框仍然提交精确整数。
- `ConfigSectionDef.hint` / `ConfigSectionRow.hint` 是新增的分区级提示字段，由页面的
  分区标题下统一渲染。

### 10.3 测试与验证

- 后端 `tests/ai/runtime/test_tool_result_limits.py`：新增 token 默认值、边界、
  非法值回落、配置校验、`load_context_config` 越界收窄测试。
- 前端 `tests/frontend/test_tool_output_display_limits_contract.py`：新增 token 字段登记与
  顺序、token 单位与 k 预设、两道上限关系 hint、新迁移的默认值与幂等写法测试。
- 验证：后端定向 **213 passed**；放大范围 **1346 passed**；前端配置相关契约
  **32 passed**；迁移工具测试（MySQL + PG）**53 passed**；
  `compile_vue_templates.cjs` **398 SFC / 0 problems**；
  `vue-tsc -b` exit 0。未跑全量，未执行 `./dev.sh`。

## 11. 后续补充：模型回读引导（2026-12-18，用户追加）

### 11.1 问题

框架卸载只在保留段末尾追加 `<<<TRUNCATED>>>` 与
`You can refer to the file in '<path>' for the truncated content if needed.`
提醒，**没有任何自动回读机制**；平台提示词此前也没有对应的规则。是否用 `Read`
读落盘文件完全靠模型自行判断，模型可能只根据保留的前段作答，甚至断言被省略的
明细「不存在」。用户确认方案一：只用提示词约束，不做平台自动回读（自动回读等于
把尾部重新塞回上下文，抵消卸载意义）。

### 11.2 落地

- `app/services/ai/agent_prompts.py` 新增
  `_PLATFORM_TOOL_RESULT_TRUNCATION_SECTION`（「## 工具结果截断与落盘回读」）：
  出现 `<<<TRUNCATED>>>` + 文件路径提示时，只要本轮任务需要被省略的部分，必须先用
  `Read` 读取提示中的完整路径再作答；禁止仅凭前段断言「只有这些 / 不存在 / 共 N 条」；
  Read 失败或无路径时如实说明截断；明确区分平台字符兜底上限的 `… [输出已截断]`
  （无落盘副本，不要去找文件）。
- 由动态能力段按 `"Read" in tool_names` 注入（与编码场景守则同口径）：
  没有绑定 `Read` 的轮次不注入，避免所有智能体白付 token，也不污染固定缓存前缀。
  仅 `<<<TRUNCATED>>>` 且带文件路径的场景命中；ChatBI 等不绑定宿主 `Read` 的执行器
  不注入本规则。
- 测试：`tests/ai/test_prompt_assembler.py` 新增两条（内容契约、动态段与 Read 门控）。
