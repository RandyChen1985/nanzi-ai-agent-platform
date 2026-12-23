# ChatBI 相对时间门禁精化设计

- 状态：已实现（2026-12-22）
- 代码入口：`app/services/ai/time_anchor.py`
- 调用点：ChatBI `tool_gate_wrapper.py`、联邦子查询门禁、联邦内存关联门禁

## 1. 背景

`TIME_RANGE_GATE` 目前从整条 SQL 文本中用正则抽所有 `YYYY-MM-DD` 字面量，
取最小/最大值后与相对时间的期望区间做交集判断。截图中的「本月」SQL 被拦截，
提示被截断，且 SQL 中可见的 `'2026-01'` / `'2026-02'` 月份枚举并不参与校验。

当前实现有三类问题：

1. **证据来源过宽**：SELECT 投影、CTE 月份标签、注释里的日期也会被当成过滤条件；
   带时分秒的时间戳、`YYYY-MM` 不被识别；不理解比较符、`BETWEEN`、`IN` 和日期函数。
2. **意图解析只取首个命中**：固定规则顺序只返回一个区间；
   「本月和上月对比」只按「上月」校验，「大后天」会先命中「后天」。
3. **拦截回执不可定位**：只有期望/实际区间的概述，没有说明是哪个 WHERE 条件触发的。

## 2. 目标与非目标

目标：

- 只把 SQL 真正日期过滤条件里的日期作为证据。
- 按比较符推导允许的日期区间，不再取整个 SQL 的全局最小/最大日期。
- 同时解析用户问题中所有相对时间区间；SQL 与任一期望区间有交集即放行。
- 拦截时给出期望区间、SQL 区间和证据 SQL 片段。
- 不改变「没有问题相对时间词就不做该校验」「没有日期证据不拦截」的前提，
  不增加“默认本月”的隐藏规则。

非目标：

- 不做结构化时间参数（方向 B）。
- 不改提示词里的时间锚点生成、不改前端展示。
- 不改修复轮上限、状态机和工具签名。

## 3. 设计

### 3.1 期望区间

新增 `resolve_relative_time_expectations(...) -> list[RelativeTimeExpectation]`：

- 在问题的所有相对时间命中选择不重叠区间，按出现位置排序，相同区间去重。
- 同一位置优先最长候选（避免「大后天」被「后天」抢占），再按原规则顺序。
- 星期几（本周三/下周五）也作为候选参与。
- 原 `resolve_relative_time_expectation(...)` 保留，返回列表第一项；提示词的主区间展示沿用。
- 仍然在存在明确绝对日期且没有任何相对时间词时不解析。

### 3.2 SQL 日期证据

新增基于 `sqlglot` 的日期证据计算（不可解析时才走原正则兜底）：

- 只遍历每个 `WHERE` / `HAVING` 的布尔表达式，忽略 SELECT 投影、CTE 输出、注释。
- 识别比较（`= > >= < <=`）、`BETWEEN`、`IN`（日期列表）中的日期表达式；
  日期表达式支持完整日期、带时分秒的时间戳、`DATE '...'`、`TO_DATE`/`STR_TO_DATE`
  以及 `CURRENT_DATE`、`DATE_ADD` / `DATE_SUB` 的日/月/年位移。
- 以日期列为 key 记录约束：AND 对同一列取交集，OR 对同一列取并集；
  非日期布尔分支视为“无约束”。任何约束无法求值时不据此硬拦。
- 日期区间以“天”为粒度、闭区间存储；`dt >= X`、`dt < Y` 等按比较符转换。
- 所有 WHERE/HAVING 作用域的约束合并为证据区间；SQL 区间与任一期望区间
  相交则放行，否则拦截。
- sqlglot 解析失败时回退老的日期字面量 min/max 逻辑（保持原有保守行为）。

### 3.3 调用点与回执

新增 `evaluate_time_range_gate(...) -> TimeRangeGateResult`：

- `blocked` / `reason` / `expectations` / `actual_intervals` / `evidence` / `used_fallback`。
- `detect_time_range_mismatch(...)` 保留为薄封装，返回 `reason`；
  增加可选关键字参数 `dialect: str | None = None`。
- ChatBI 与联邦子查询调用点传自己的 `dialect`；联邦内存关联是 DuckDB，传 `"duckdb"`。
- 拦截 reason 包含所有期望区间、SQL 日期区间（不限/单边区间有可读写法）
  以及最多 3 条截断的证据 SQL；`build_time_range_gate_message` 文案保持不变。

## 4. 测试策略

在 `tests/ai/test_time_range_gate.py` 先写失败测试并运行确认失败，再实现：

- 月份枚举 CTE / SELECT 日期常量 / 注释：不再参与证据。
- 原有 WHERE 错误年份、错误区间仍拦截。
- `dt >= ... AND dt < ...` 的边界语义：上界为 12-01 不含 12 月 → 拦截。
- `BETWEEN`、`IN`、OR 并集、AND 交集。
- 带时分秒的时间戳识别。
- 时间函数按 `now` 求值（陈旧的当前日期表达式不误拦）。
- 多相对时间：「本月和上月对比」只查本月或只查上月都不误拦。
- 「大后天」不再被「后天」抢占。
- sqlglot 解析失败回退老逻辑仍能拦截。
- 无相对时间词、无日期证据保持放行。

定向命令：

```bash
.venv/bin/python -m pytest tests/ai/test_time_range_gate.py tests/ai/test_time_anchor.py -q
.venv/bin/python -m pytest tests/ai/runners/test_data_agent_runner.py -k "time_range" -q
```

不跑全量；前端不涉及。
