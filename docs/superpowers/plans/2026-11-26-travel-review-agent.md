# 差旅审核 Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 跑通出差申请智能审核：试跑/试投 → 事件入站 → 异步结论卡 → picc 展示 → 人确认 submit。

**Architecture:** 方案 C。领域服务读 Portal 详情，写入事件中心并创建 review run；派发差旅审核 Agent（或规则引擎同 schema）；picc 轮询展示。

**Tech Stack:** FastAPI、Weaver Portal client、Event ingress/dispatch、AgentScope agent_service、picc Vue3。

## Global Constraints

- Python 3.11 only；不运行时调 Mozi HTTP
- 第一期仅 `workflowId=63`；测试 OA
- 结论必须是 v0.1 JSON schema，禁止自由文本冒充成功
- 功能交付补测试并更新 `tests/CHECKLIST.md`
- picc P1–P4 同期改

---

### Task 1: 结论卡 schema + 规则构建（TDD）

**Files:**
- Create `app/services/approval/travel_review.py`
- Create `tests/services/approval/test_travel_review.py`

- [ ] 写失败用例：用 `2107180` 形态 fixture（含退回轨迹）断言 `decision/reasons/field_checks`
- [ ] 实现 `build_travel_review_card(detail_dict) -> dict` + `parse_agent_review_json(text)`
- [ ] 跑通 pytest

### Task 2: review run 编排（weaver 可用）

**Files:**
- Create `app/services/approval/domain/review_runner.py`
- Modify `app/services/approval/domain/service.py`
- Modify `app/api/portal/endpoints/smart_approval.py`
- Tests: `tests/services/approval/test_review_runner.py`

- [ ] `start_review_run` 在 weaver 服务可用：pending → 异步读单+出卡 → succeeded/failed
- [ ] weaver 模式不再对 review/runs 返回 501
- [ ] mock Portal + 规则卡，不打真 LLM

### Task 3: trial-runs + 事件入站

**Files:**
- Modify `smart_approval.py`（`POST /trial-runs`）
- Create/modify event bootstrap helper
- Tests for trial body validation + per-id run creation

- [ ] `POST /api/portal/apps/approval/trial-runs` `{request_ids:[…]}`
- [ ] 每单：读详情（需 OIDC）→ 入站事件 `approval.travel_review` → review run
- [ ] 返回 `{runs:[{request_id,case_id,run_id,event_id?}]}`

### Task 4: 种子 Agent

**Files:**
- `db-prod/V240-seed-travel-review-agent.sql`
- `db-prod-pg/V140-seed-travel-review-agent.sql`
- `env.example`：`TRAVEL_REVIEW_AGENT_ID`

### Task 5: picc P1–P4

**Files (picc repo):**
- `src/api/smartApproval.ts` — trial-runs API + review_content 类型
- `src/views/InboxView.vue` — 试跑入口
- `src/views/CaseView.vue` — 决策区绑 v0.1；打开后轮询
- `src/views/LoginView.vue` — OIDC 粘贴录入
- 契约/自测说明

### Task 6: CHECKLIST + 实机验收

- [ ] 更新 `tests/CHECKLIST.md`
- [ ] 定向 pytest；`./dev.sh`；picc 试跑 `2107180`
