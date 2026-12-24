# ChatBI 最终 SQL 门禁：显式 query_role 与 probe 参考回答

## 背景

当前 `is_diagnostic_sql()` 只看 SQL 文本形态，`SELECT DISTINCT ... LIMIT`、
不带 `WHERE` 的 `COUNT(*)`、`IS NOT NULL + LIMIT` 等会被判成「诊断 SQL」。
这类写法同样可能是合法的最终业务查询，用户侧表现为「等待最终查数复核 /
处理未完成」的误拦。

同时，`diagnostic_sql_pending_final` 的修复预算只有 2 次；多步分析里模型很容易
再次被形态规则命中，最终丢弃已有成功结果、只返回 error 兜底文案。

## 目标

1. 保留「探查样本不能直接当作最终业务结论」的原则，不重新打开历史上的
   「诊断 SQL 洗白」漏洞。
2. 去掉文本形态猜测作为硬门禁依据，改为模型显式声明 SQL 角色。
3. 修复预算耗尽时不再只给 error 兜底：有可用的探查结果时给出明确标注的参考回答。

## 设计

### 1. `execute_sql_query` 增加 `query_role`

- `query_role` 可选值：`final`（默认）与 `probe`。
- `final`：准备作为回答依据的最终业务查询；不受任何 SQL 文本形态判定限制。
- `probe`：仅用于取候选值、验证筛选值、分段定位等；返回数据不能直接作为回答依据。
- 工具 schema、函数签名与调用透传同步增加；提示词要求模型调用时显式声明角色，
  并要求原有的「诊断 SQL」提示语带上 `query_role=probe`。

### 2. 状态机改为按显式角色判定

- `is_diag = query_role == "probe"`。显式 probe 在修复轮里也必须保持 probe，
  不能被旧的 `next_sql_is_final_business_query` 静默升格成 final——否则一次 SQL
  错误后旧标记残留，仍可能把 probe 空结果当最终空结果放行。
- 只有「未传 `query_role`」（参数缺失 / `None`）这个兼容情形才默认 final；显式给了
  空串、纯空白或无法识别的角色值时保守按 probe 处理，避免拼写或填空静默绕过门禁。
- `probe` 返回数据时沿用 `diagnostic_sql_pending_final`，同时缓存
  `last_probe_sql_output` / `last_probe_sql_args`，并置跨 repair reset 保留的
  `probe_result_unfinalized=True`（`pending` 在进入 repair 时会被必清，不能单靠它）。
- `final` 成功后清除 pending，行为和原来的非诊断成功 SQL 一致。
- 成功的 `final`（含被接受的可信空结果）或平台自动重试成功后清除
  `probe_result_unfinalized`；它只表示「probe 数据尚未被 final 确认」。
- `is_trusted_empty_result` 增加 `query_role` 入参：显式 probe 仍判不可信空；
  显式 final 跳过 `is_diagnostic_sql()` 的文本形态检查；未传 role 的旧调用方
  保持原有行为。
- `is_diagnostic_sql()` 不再参与 `tool_result_handlers` 的硬门禁，仅保留为
  文本提示/兼容判定。
- 显式 probe 的空结果或 SQL 错误不进入平台「空结果筛选自动重试 / WHERE 样例自动
  重试」的成功短路，避免自动修正后把 probe 结果悄悄升格为成功最终结果；仍按
  probe 的角色要求模型以 `query_role=final` 重跑。
- `tool_gate_wrapper` 里 probe 不读写 `successful_sqls` 成功缓存、不写
  `last_successful_sql_output`：否则模型按提示用 `query_role=final` 重跑同一条
  SQL 会命中 SQL repeat gate，而且 probe 数据会污染成功结果缓存。
- probe 也不写 `model_result_scope`（只有 `chatbi_insight_meta` 读它）；repair reset
  清空 scope，平台自动重试成功（`apply_auto_retry_sql_result`）按新结果重建，
  避免后续 final 的抽样/披露元数据错用 probe 的范围。
- probe 空结果置 `empty_sql_from_probe=True`：进入 `empty_sql_result` 修复 reset
  时不再无条件设置 `expecting_final_sql_after_diagnostic`（否则下一条 final 空
  结果会被当成「无数据」直接放行，跳过可信空判断与空结果自动重试）；reset 消费
  一次后清掉该 flag。
- 显式 probe 的「不属于当前指定的数据集」SQL 错误不再自动升级联邦查询（联邦执行器
  会直接发 success `chatbi_insight_meta`）；先走 sql_error 修复轮，模型用
  `query_role=final` 重跑后才允许升级。
- `execute_sql_query` 的 RuntimeToolSpec 设 `is_concurrency_safe=False`：SQL 结果会写
  共享 `DataRunState`（`pending_sql_tool_full_output` 等），并发 final/probe 会错配
  tool_call 结果；由 AgentScope 按批串行执行。
- 只要 `diagnostic_sql_pending_final` 仍为 true，repeat-gate 缓存复用、
  platform-auto-retry 合成、时长异常 soft-tip 这些「成功短路」都不能覆盖它；
  否则并发 tool call 或带缓存恢复态下会拿 probe 结果走 success 合成、绕过限定语。
  进入 repair 时同时清掉旧的 `sql_repeat_gate_block`。

### 3. 修复预算耗尽后的参考回答

修复轮结束后若 `probe_result_unfinalized` 仍成立且存在探查结果、且没有其它
硬阻断错误，则（模型在 repair 轮只回文本、没有真正跑 final SQL，同样会耗尽
missing_sql 预算后落到这里；不再只看 `diagnostic_sql_pending_final`，否则第一次
repair reset 把它清零后，参考回答就基本触发不了。同时要求 `current_repair_kind`
只落在允许集合 `{"", "missing_sql", "diagnostic_sql_pending_final"}`——
`schema_ambiguous`、`sql_plan_missing`、`schema_miss` 等仍在待修复的 kind
不能被带限定的参考回答抢跑）：

- 输出 warning log「基于探查结果生成参考回答」；该 warning 由 native_turn 统一发，
  cached synthesis 在该 reason 下不再重复发同标题 success 日志；
- 把最近一次 probe 结果作为本轮缓存结果，调用已有的
  `_synthesize_from_cached_sql_result(reason="diagnostic_probe_best_effort")`；
- 合成提示要求模型不要自行重复限定语、直接输出参考性分析，由平台在首个非空正文
  delta 到达时统一前置流式输出「这是基于探查结果的参考，尚未完成最终业务 SQL 复核，
  不代表最终业务口径」限定语（零闪屏、不触发末尾 `retraction` 清空 `ttft_ms`；
  首块纯空白 delta 不提前发限定语，首个正文前导空白会 lstrip）；
  流结束后再由平台兜底校验（开头 200 字含两个关键语即放行，缺失时才用 `retraction`
  补齐；合成异常已回退到 `SYNTHESIS_FAILED_FALLBACK` 文案时不加限定语；若异常
  发生在已流出部分正文之后，用 `retraction` 把限定语前缀+残文整体替换为兜底文案，
  不追加成半截残文+兜底）；
- 该参考回答不发布 success/final 语义的 `chatbi_insight_meta`，同时清空上一轮
  final 的 `current_result_id` 与 `followup_data_saved`，避免把 probe 结果标成
  最终 SQL 或造成 result_id / 可视化入口与表格/final_sql 错配；
- 若同一轮早先的 final 成功已经发出过 `reusable_result_status(saved)`，回退时
  再发一条 `status=fallback` 的补偿事件；pipeline 的 execution step 收到后清掉
  shared_state 里的旧 reusable_result_status，避免内存已清但落库仍引用旧结果；
- 若没有可用 probe 结果或存在其它硬阻断错误，仍走原 `emit_final_guard`。

结果被抽样/截断的披露继续使用现有 `model_result_scope` / `truncated` 等元数据，
不再依赖 SQL 文本形态。

## 验收

- 显式 `query_role=final` 的 `SELECT DISTINCT ... LIMIT`、无 `WHERE` 的 `COUNT(*)`
  等不再触发 `diagnostic_sql_pending_final`；
- 显式 `query_role=probe` 的普通聚合查询仍会进入「执行最终 SQL」修复；
- 一次 SQL 错误后旧 final 标记残留，也不会把下一条显式 probe 空结果升格为
  「可信空 / 可回答」；
- 显式 probe 的空结果不走空结果自动重试成功路径；
- probe 结果空结果与 final 空结果的可信判定按角色区分；
- 预算耗尽时有探查结果会产生带「探查结果、非最终口径」限定的参考回答，
  不发布 success 型 insight meta，没有结果时保留原兜底；
- 原有 SQL 文本形态规则的单测不回归，仅用于提示/兼容。
