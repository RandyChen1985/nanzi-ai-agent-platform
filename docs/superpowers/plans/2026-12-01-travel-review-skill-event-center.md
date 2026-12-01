# 差旅预审技能化 + 事件中心查结局 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把差旅预审统一为「事件中心入站 → Agent 挂载 skill/tools 自治判定 → dispatch 存完整卡 → picc 查结局轮询」；清掉服务内硬编码规则卡主路径。

**Architecture:** 平台技能 `travel-review-checklist` + 工具 `run_travel_rule_checks`（对标 invoice-recognition）；Agent 新版本挂载二者；`resolve_card_from_dispatch` 优先采信 Agent 完整卡，仅显式降级时 Rule-only；picc 主取数改 V1 查结局。写作技能须遵守 `.agent/skills/writing-skills/SKILL.md`。

**Tech Stack:** Python 3.11、FastAPI、现有事件派发 `chat_completion`、pytest `no_infrastructure`、picc `:8010` TypeScript/Python。

**Spec:** `docs/superpowers/specs/2026-12-01-travel-review-skill-event-center-design.md`

## Global Constraints

- Python 3.11 only；不引入 React。
- 不 `git commit` / 不 push（除非用户另指令）。
- 功能交付须补测并更新 `tests/CHECKLIST.md`（nanzi）与 picc 对应用例。
- 禁止只改 prompt/服务 merge 却声称已技能化；必须落 `skill_seeds/travel-review-checklist/`。
- 清理旧主路径：ingest/出卡不得再「静默必跑 rule + merge partial」当真路径；降级须带标记。
- 连真实开发库禁止无 WHERE 清表。

---

## File map

| 文件 | 职责 |
| --- | --- |
| `app/services/ai/skill_seeds/travel-review-checklist/SKILL.md` | 技能正文（强制先调工具） |
| `app/services/ai/skill_seeds/travel-review-checklist/references/check-catalog.md` | 检查目录参考（可选） |
| `app/services/ai/tools/travel_rule_checks_tool.py` | `run_travel_rule_checks` 工具（迁/包一层现有纯函数） |
| `app/services/ai/tools/registry.py` | 注册工具 |
| `app/services/approval/travel_review.py` | 规则函数改为工具/技能的实现库；去掉「主路径必 merge」语义文档 |
| `app/services/approval/travel_events.py` | 出卡：优先完整 Agent 卡；降级 Rule-only 带标记；停止 ingest 静默预跑当主路径 |
| `db-prod/V245-*.sql` / `db-prod-pg/V145-*.sql` | Agent 新版本 skills+tools+prompt；路由 prompt 对齐 |
| `picc/server/app/domain/dispatch.py` + `outcome_query.py` | 主轮询查结局取卡 |
| `tests/...` | 工具/技能契约、出卡路径、picc 取数 |

---

### Task 1: 平台工具 `run_travel_rule_checks`（TDD）

**Files:**
- Create: `app/services/ai/tools/travel_rule_checks_tool.py`
- Modify: `app/services/ai/tools/registry.py`
- Test: `tests/ai/tools/test_travel_rule_checks_tool.py`

**Interfaces:**
- Produces: `async def run_travel_rule_checks(detail: dict | str) -> dict` 返回 `{ok, rule_checks, llm_check_ids, error?}`；内部调用 `travel_review.run_travel_rule_checks` / `normalize_travel_detail` / `build_agent_prompt_payload` 的纯逻辑。

- [ ] **Step 1:** 写失败用例（缺字段、出差样例 7 项 rule、非法 JSON）
- [ ] **Step 2:** 实现工具并注册（对标 `recognize_invoice`）
- [ ] **Step 3:** pytest 绿
- [ ] **Step 4:** 更新 `tests/CHECKLIST.md` 一行

---

### Task 2: 技能包 `travel-review-checklist`（writing-skills）

**Files:**
- Create: `app/services/ai/skill_seeds/travel-review-checklist/SKILL.md`
- Create: `app/services/ai/skill_seeds/travel-review-checklist/references/check-catalog.md`（可选）
- Test: `tests/ai/test_travel_review_checklist_skill_contract.py`（读 SKILL 契约：强制点名工具、description 无流程摘要）

**Interfaces:**
- Consumes: Task 1 工具名 `run_travel_rule_checks`
- Produces: 可被 Agent `skills` 数组引用的 skill_id `travel-review-checklist`

- [ ] **Step 1:** 按 writing-skills：description 仅触发条件；正文强制流程
- [ ] **Step 2:** 契约测红→绿
- [ ] **Step 3:** CHECKLIST 一行

---

### Task 3: Agent / 路由迁移挂载 skill+tools

**Files:**
- Create: `db-prod/V245-travel-review-skill-tools-agent.sql`
- Create: `db-prod-pg/V145-travel-review-skill-tools-agent.sql`
- Modify: `app/services/approval/travel_events.py`（`TRAVEL_REVIEW_PROMPT_TEMPLATE` / ensure 路由 prompt）
- Test: `tests/services/approval/test_travel_review_agent_skill_seed_contract.py`（读迁移 SQL：skills 含 travel-review-checklist、tools 含 run_travel_rule_checks）

- [ ] **Step 1:** 新 PUBLISHED 版本：skills/tools 非空；prompt 要求先调工具再出完整卡
- [ ] **Step 2:** 路由 prompt 同步；本地 PG 执行 V145（开发库）
- [ ] **Step 3:** 契约测 + CHECKLIST

---

### Task 4: 清理服务端「静默 rule+merge」主路径

**Files:**
- Modify: `app/services/approval/travel_events.py`（`resolve_card_from_dispatch`、`build_travel_review_ingest_body`）
- Modify: `app/services/approval/travel_review.py`（文档与降级 API）
- Modify: `tests/services/approval/test_travel_review*.py` / `test_review_runner.py`（断言改：完整卡优先；降级带标记；不再要求 ingest 必含预跑 rule 为主语义）

**Interfaces:**
- Produces: `resolve_card_from_dispatch` — Agent 输出已是完整可校验卡 → **直接采用**；仅解析失败/空内容且有 detail → Rule-only + `degraded`/`source.degraded` 类标记

- [ ] **Step 1:** 改测为新语义（先红）
- [ ] **Step 2:** 实现清理；删除/停止主路径上对 merge partial 的默认依赖
- [ ] **Step 3:** 全 approval 差旅相关定向测绿 + CHECKLIST

---

### Task 5: picc 主取数改为查结局

**Files:**（仓库 `/Users/xieyue/Documents/ChatGPT/AgentScope/picc`）
- Modify: `server/app/domain/dispatch.py`（`poll_and_route` / hydrate：有 UUID `event_id` 时用查结局 JSON 映射卡）
- Modify: `server/app/domain/outcome_query.py`（若需返回解析后的 review 卡）
- Modify: `src/api/smartApproval.ts` / CaseView 若前端仍只信 review/runs 内容则改为终态以 event 为准
- Test: `server/tests/test_outcome_query.py` 等

- [ ] **Step 1:** 查结局成功则以其 checks 写 ai_card；review/runs 仅作 running/succeeded 信号
- [ ] **Step 2:** 测绿
- [ ] **Step 3:** 文档/注释标明真相源

---

### Task 6: 回归与清单

- [ ] nanzi: approval + tools + skill 契约定向 pytest
- [ ] picc: outcome 相关测
- [ ] 确认旧「服务 merge 必出 7+2」类断言已改或删除
- [ ] `tests/CHECKLIST.md` 汇总一行「差旅技能化+清旧主路径」

---

## 并行建议

- Task 1 ∥ Task 2 ∥ Task 5（picc）可并行起步；Task 3 依赖 1+2 名称；Task 4 依赖 3 的语义但可与 5 并行收尾；Task 6 最后。
