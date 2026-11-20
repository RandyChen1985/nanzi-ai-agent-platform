# 应用中心 P0（平台路径）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按定稿 ADR 交付应用中心 P0：只读样板壳、接线最小集、通道②验收路径；为通道①与 §10 底座整改铺路。

**Architecture:** 站内场景 App 经统一门户身份调用 Mozi；每个 App 有稳定 `app_id`。P0 先建费用分析只读壳，再加服务端最小授权/`app_id`/运行停用校验，最后接通已发布 Agent（通道②）。审批示意壳保留但不计入平台闭环验收。

**Tech Stack:** Vue 3 + TypeScript；FastAPI + Pydantic；pytest（`tests/frontend` 契约 + 后端单测）；配置 catalog 过渡，Phase 1 再上 `app_catalog` 表。

**规格：** [`docs/superpowers/specs/2026-11-20-app-center-mozi-design.md`](../specs/2026-11-20-app-center-mozi-design.md)（§1.2 D1–D6、§8.2、§8.3）

## Global Constraints

- Python 3.11；不代跑 `./dev.sh`。
- 不做商店四件套、不做审批业务闭环、不做外链 SSO、不做出站 B。
- 无权威源回写、无假数据当应用闭环汇报。
- §8.2 验收前必须具备 §8.3 **P0-0b 接线最小集**。
- MySQL / PG 迁移成对；本 P0 尽量用配置 + 现有权限机制，完整运营后台 Phase 1。
- 测试：相关 pytest；前端契约 `pytest --confcutdir=tests/frontend tests/frontend/test_app_center_contract.py`。

---

## 文件结构

| 文件 | 责任 |
| --- | --- |
| Create `frontend/src/views/apps/ExpenseAnalysisApp.vue` | 费用分析只读样板壳（D2） |
| Modify `frontend/src/router/index.ts` | 注册 `/dashboard/apps/expense`（在 `:slug` 之前） |
| Modify `frontend/src/constants/appCenterCatalog.ts` | `app_id`、费用状态改「示意」、常用键用户维 |
| Modify `frontend/src/utils/sessionCleanup.ts` | 登出清常用键 |
| Modify `frontend/src/views/AppCenter.vue` / drawer 若需 | 打开时带 `app_id` 上下文 |
| Create `app/services/app_center/` + API | P0-0b：解析 app、运行状态、最小授权 |
| Modify Agent 调用入口或薄 BFF | 请求携带可信 `app_id` 并校验 |
| Modify `ExpenseAnalysisApp.vue` | P0-1：通道②调已发布 Agent + 展示 execution id |
| Modify `tests/frontend/test_app_center_contract.py` | 契约跟进 |
| Create `tests/services/app_center/...` | 最小集单测 |
| Modify `tests/CHECKLIST.md` | 勾选应用中心 P0 项 |

---

### Task 1: P0-0 只读样板壳 + 目录诚实状态（D2 / D1 修补）

**Files:**
- Create: `frontend/src/views/apps/ExpenseAnalysisApp.vue`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/constants/appCenterCatalog.ts`
- Modify: `frontend/src/utils/sessionCleanup.ts`
- Modify: `frontend/src/views/apps/AppStub.vue`（「日抛」文案 →「场景」）
- Modify: `tests/frontend/test_app_center_contract.py`
- Modify: `tests/CHECKLIST.md`

**交付：**

- 路由 `apps/expense` → `ExpenseAnalysisApp`（只读 UI：概览区 +「即将接 Agent」区；无假「可用」业务数据冒充闭环）。
- 目录中 `expense`：`status: "示意"`（接通通道②前不得标「可用」）；`id` 即 `app_id`。
- 常用：storage key 含用户维度；`sessionCleanup` 清理。
- 审批壳保留；契约测断言费用专用路由存在、费用不为「可用」直至接线。

- [x] **Step 1:** 写/改失败契约测（费用专用路由、`ExpenseAnalysisApp`、费用 status≠可用、常用用户维）
- [x] **Step 2:** 实现壳 + 路由 + catalog + cleanup
- [x] **Step 3:** `pytest --confcutdir=tests/frontend tests/frontend/test_app_center_contract.py` 通过
- [x] **Step 4:** Commit：`feat(app-center): add expense read-only sample shell (P0-0)`

---

### Task 2: P0-0b 接线最小集

**Files:**
- Create: `app/services/app_center/runtime.py`（或同类）：`resolve_app(app_id)`、`assert_app_callable(user, app_id)`（停用→拒绝；无授权→拒绝）
- Create: 配置源（Phase 0：Python/YAML/与 catalog 对齐的服务端清单，含 `runtime_enabled`、绑定 agent_id 可选）
- Create: `app/api/portal/endpoints/app_center.py`：`GET /apps/{app_id}`、`POST /apps/{app_id}/invoke` 骨架或校验中间件
- Modify: 门户路由挂载
- Test: `tests/services/app_center/test_runtime_gate.py`

**交付：**

- 服务端认 `app_id`；运行停用拒绝新执行；未授权拒绝（最小：登录用户 + app 在清单且 enabled；完整 RBAC 码 Phase 1）。
- 前端打开/调用携带 `app_id`；直打 API 无合法上下文则失败。

- [x] **Step 1:** 失败测：停用 app / 未知 app_id / 无会话
- [x] **Step 2:** 实现最小 gate + 配置
- [x] **Step 3:** 测通 + Commit：`feat(app-center): add P0-0b app runtime gate`

---

### Task 3: P0-1 通道②接通只读样板（D3）

**Files:**
- Modify: `ExpenseAnalysisApp.vue` + API client
- Modify: invoke 走已发布 Agent（沿用现有 chat/completion 能力）
- Modify: catalog 费用 → 接线成功后可标「可用」
- Test: 契约 + 服务测（mock Agent）

**交付：**

- 登录 → 应用中心打开费用分析 → 触发分析 → 展示结果 + **execution / conversation id 可追溯**。
- 权限拒绝与失败态可区分（非空成功）。

- [x] **Step 1:** 失败测（无 agent 绑定、gate 拒绝、awaiting 不伪装成功）
- [x] **Step 2:** 接线 UI + 后端 invoke（`APP_CENTER_EXPENSE_AGENT_ID`）
- [x] **Step 3:** 测通 + Commit：`feat(app-center): wire expense sample to Agent channel-2`

---

### Task 4:（后续独立计划）P0-2 §10 底座 + 通道①

不在本计划展开实现步骤；另开 `2026-11-20-event-base-hardening.md`。本计划完成后更新 ADR §7 资产表「只读样板已存在」。

---

## 完成定义

- [x] D2 壳可打开；目录状态诚实
- [x] P0-0b 最小 gate 可单测证明
- [x] D3 通道②在只读样板上可演示追溯 id（配置 Agent 后）
- [x] `tests/CHECKLIST.md` 已更新
- [x] 未宣称审批闭环 / 通道①已验收

## 交付说明（给验收人）

1. `./dev.sh` 重启后打开 `/dashboard/app-center` → **费用分析**。
2. 在 `.env` 增加 `APP_CENTER_EXPENSE_AGENT_ID=<已发布Agent的id>` 并重启。
3. 点「分析费用」，应看到摘要与 `execution_id`。
4. **不在本期**：审批闭环、通道①、完整权限运营后台（见 ADR §8.3 P0-2 / P1）。
