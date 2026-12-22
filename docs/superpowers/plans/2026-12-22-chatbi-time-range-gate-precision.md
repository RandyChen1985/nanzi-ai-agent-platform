# ChatBI 时间门禁精化实施计划

> 按顺序内联执行；步骤使用 `- [ ]` 跟踪。

**Goal:** 让 `TIME_RANGE_GATE` 只根据 SQL 真实日期谓词判断，支持多相对时间段，并给出可定位的拦截回执。

**Architecture:** `time_anchor.py` 新增多时间期望解析与 `evaluate_time_range_gate` 结果对象；新增 sqlglot 谓词级日期区间推导，解析失败回退旧正则；三个调用点传方言。前端和工具签名不变。

**Tech Stack:** Python 3.11、sqlglot、pytest。

---

### Task 1: 失败测试

**Files:**
- Modify: `tests/ai/test_time_range_gate.py`

- [x] 写测试覆盖：投影/CTE/注释日期不参与、`<` 边界拦截、OR 并集、时间戳、日期函数、多相对时间、`大后天`、解析失败回退、回执包含证据。
- [x] 运行 `.venv/bin/python -m pytest tests/ai/test_time_range_gate.py -q`，确认新测试因旧实现的行为失败。

### Task 2: 多相对时间期望

**Files:**
- Modify: `app/services/ai/time_anchor.py`

- [x] 新增 `resolve_relative_time_expectations`，按出现位置选择不重叠的最长候选并去重。
- [x] 原 `resolve_relative_time_expectation` 改为返回第一项；抽取单条期望构建函数，复用现有锚点日历。
- [x] 运行相对时间测试，确认通过。

### Task 3: sqlglot 日期证据与门禁结果

**Files:**
- Modify: `app/services/ai/time_anchor.py`

- [x] 增加日期字面量/日期函数求值、区间并交、谓词提取的私有函数。
- [x] 增加 `TimeRangeGateResult` 与 `evaluate_time_range_gate`；`detect_time_range_mismatch` 保留签名并增加可选 `dialect`。
- [x] 解析失败回退旧的正则与 min/max；规范化拦截文案，包含期望区间、SQL 区间、证据。
- [x] 运行 `tests/ai/test_time_range_gate.py`，确认全部通过。

### Task 4: 调用点与定向回归

**Files:**
- Modify: `app/services/ai/runners/chatbi/tool_gate_wrapper.py`
- Modify: `app/services/ai/executors/federated_subquery_gates.py`
- Modify: `app/services/ai/executors/federated_executor.py`

- [x] 单源、联邦子查询传当前 `dialect`；DuckDB 关联传 `"duckdb"`。
- [x] 运行 `.venv/bin/python -m pytest tests/ai/test_time_range_gate.py tests/ai/test_time_anchor.py -q`。
- [x] 运行 `.venv/bin/python -m pytest tests/ai/runners/test_data_agent_runner.py -k "time_range" -q`。
- [x] 查看 diff，确认没有无关修改；不运行全量，不提交。
