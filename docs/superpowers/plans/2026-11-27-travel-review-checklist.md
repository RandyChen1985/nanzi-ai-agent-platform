# 差旅预审检查清单 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把差旅预审从「薄 Agent 出结论」升级为「固定检查清单（Rule 先 + LLM 语义）→ 代码汇总 → 同一份 checks 喂 UI/队列」。

**Architecture:** 平台侧归一化详情并跑 rule checks；Agent 只评 `purpose_quality` / `reject_addressed` 并写 headline/批注；`merge_travel_review_card` 合并且 rule hard 不可覆盖；`map_travel_card_to_queue` 按 hard fail→decide 修正。

**Tech Stack:** Python 3.11、现有 `travel_review.py` / `travel_events.py` / `queueing.py`、pytest `no_infrastructure`、Agent 种子 SQL、picc 决策区。

## Global Constraints

- Python 3.11 only；不引入 React。
- 检查目录固定 9 项；LLM 不得增删 id。
- Rule 始终执行；Agent 失败仍可 rule-only 出卡。
- 不自动 Portal submit。
- 功能交付须补测并更新 `tests/CHECKLIST.md`。

---

## File map

| 文件 | 职责 |
| --- | --- |
| `app/services/approval/travel_review.py` | 归一化、rule、merge、汇总、校验（扩展 checks） |
| `app/services/approval/travel_events.py` | prompt 摘要+rule_checks；解析走 merge |
| `app/services/approval/domain/review_runner.py` | Agent 失败时 rule-only 成功路径 |
| `app/services/approval/domain/queueing.py` | 新队列映射 + checks_summary |
| `db-prod/V242-…` / `db-prod-pg/V142-…` | Agent prompt v2 |
| `tests/services/approval/test_travel_review*.py` | 单测 |
| `tests/services/approval/test_queueing.py` | 队列 |
| picc 决策区组件 | 渲染 checks（若本仓无 picc 源码则契约/文档约定） |

---

### Task 1: 归一化 + rule checks + 汇总（TDD）

**Files:**
- Modify: `app/services/approval/travel_review.py`
- Modify: `tests/services/approval/test_travel_review.py`
- Create if needed: `tests/services/approval/test_travel_review_checklist.py`

- [ ] 写失败用例：`fields`/`approval_trail` 形态、`&nbsp;` 清洗、门禁指纹、`2107180` prior_reject、merge 防覆盖
- [ ] 实现 `normalize_travel_detail` / `run_travel_rule_checks` / `summarize_from_checks` / `merge_travel_review_card`
- [ ] `validate_travel_review_card` 接受并校验 `checks[]`；`build_travel_review_card` 改为 rule+汇总（可无 LLM）
- [ ] 跑测通过

### Task 2: 事件 prompt + 解析合并 + runner

**Files:**
- Modify: `travel_events.py`, `review_runner.py`
- Modify: 相关 tests

- [ ] prompt 改为 detail_digest + rule_checks
- [ ] `resolve_card_from_dispatch`：解析 agent 后与 rule merge；失败则 rule-only
- [ ] runner：入站前算 rule，失败仍 succeeded（按 spec）
- [ ] 跑测通过

### Task 3: 队列映射

**Files:**
- Modify: `queueing.py`, `test_queueing.py`, `test_travel_inbox_queue.py`

- [ ] hard fail / challenge → decide；仅 soft warn → confirm；全绿 → auto
- [ ] `travel_card_list_fields` 增加 checks_summary
- [ ] 跑测通过

### Task 4: Agent 种子 prompt v2

**Files:**
- Create: `db-prod/V242-travel-review-agent-checklist-prompt.sql`
- Create: `db-prod-pg/V142-travel-review-agent-checklist-prompt.sql`

- [ ] 新版本：只评语义 id + headline/comment；禁止改写 rule

### Task 5: CHECKLIST + 定向验证

- [ ] 更新 `tests/CHECKLIST.md`
- [ ] 跑 approval/travel/queueing 相关 pytest；汇报 passed 数
