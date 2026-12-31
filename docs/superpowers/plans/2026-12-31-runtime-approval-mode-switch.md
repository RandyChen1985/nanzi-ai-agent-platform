# 生成中切换审批模式（运行时即时生效）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 会话生成中可把审批模式放宽（如「请求批准」→「自动批准」），当前轮后续工具调用立即按新模式判定，已挂起的可安全放行确认自动确认。

**Architecture:** 后端新增会话级「运行时审批模式覆盖」（Redis + 内存兜底），工具 `check_permissions` 每次实时解析 `覆盖 ?? 实例固化值`；ASK 时在工具实例记录 `auto_confirm_modes` 并随确认事件下发，前端在切换成功后据此自动确认已挂起卡片。前端在生成中允许打开菜单并仅可放宽，切换时调用新接口。

**Tech Stack:** FastAPI + Pydantic 2 + SQLAlchemy 2 async + Redis；Vue 3 + TypeScript + Vite；pytest / node 行为脚本。

---

### Task 1: 运行时审批模式 store 与判定辅助

**Files:**
- Create: `app/services/ai/runtime/agentscope/runtime_approval_mode.py`
- Test: `tests/ai/runtime/test_runtime_approval_mode_switch.py`

- [ ] 写失败测试：`runtime_approval_modes.set/get/clear`（no_infrastructure，走内存兜底）、`is_approval_mode_widening` 四档排序、`resolve_runtime_approval_mode` 自身/父会话/回退。
- [ ] 实现模块，导出 `runtime_approval_modes`、`normalize_runtime_approval_mode`、`is_approval_mode_widening`、`resolve_runtime_approval_mode`。
- [ ] 跑 `pytest tests/ai/runtime/test_runtime_approval_mode_switch.py -q`。

### Task 2: 工具权限判定读取运行时覆盖 + 记录 auto_confirm_modes

**Files:**
- Modify: `app/services/ai/runtime/agentscope/tools.py`（`AgentScopeRuntimeTool.check_permissions` / `AgentScopeNativeApprovalTool.check_permissions`，约 L1171 / L1596）
- Test: `tests/ai/runtime/test_runtime_approval_mode_switch.py`

- [ ] 写失败测试：monkeypatch `runtime_approval_modes.get` 返回 `allow`，实例 `ask` 的普通工具 → ALLOW；返回 `deny` → DENY；普通 ASK 的 `auto_confirm_modes == ["allow","unattended"]`；删除保护 ASK → `["unattended"]`；不可解析删除 → `[]` 且 unattended 仍 DENY。
- [ ] 两个 `check_permissions` 开头重置 `self.auto_confirm_modes = []` 并解析有效模式；方法体内 `self.approval_mode` → 局部 `approval_mode`；各 ASK 返回点写入 `auto_confirm_modes`。
- [ ] 跑测试。

### Task 3: 确认事件携带 auto_confirm_modes

**Files:**
- Modify: `app/services/ai/runtime/agentscope/event_stream.py`（`stream_pending_tool_interrupt` 的 yield，约 L350-380）
- Test: 在 Task 2 测试文件加对 `_auto_confirm_modes_for` 辅助函数的用例（从 tools 列表按工具名取实例属性，找不到返回 `[]`）。

- [ ] 在 event_stream 中按 `tool_name` 查对应工具实例，取 `auto_confirm_modes`（仅 `kind == "permission"`），写入事件字段。
- [ ] 跑相关测试。

### Task 4: 后端接口 + 新一轮清除

**Files:**
- Modify: `app/api/v1/endpoints/chat.py`（新增 Pydantic 请求模型 + `POST /conversations/{conversation_id}/approval-mode`；`_clear_conversation_runtime_state` 中清除覆盖）
- Modify: `app/services/ai/pipeline/steps/context_step.py`（`begin_new_turn` 后清除覆盖）
- Test: `tests/api/v1/test_chat_runtime_approval_mode.py`

- [ ] 写失败测试：非法模式 400、收严 400、缺少 from 且无现存覆盖 400、放宽成功 200 且 store 写入、会话不归属 404、未登录 401。
- [ ] 实现接口（复用 `_require_chat_user_id`、`_conversation_belongs_to_user`、`StandardResponse`），接口内只放宽。
- [ ] `_clear_conversation_runtime_state` 与 context_step 清覆盖。
- [ ] 跑 `pytest tests/api/v1/test_chat_runtime_approval_mode.py tests/ai/runtime/test_runtime_approval_mode_switch.py -q`。

### Task 5: 前端共享判定与审批控件放开

**Files:**
- Modify: `frontend/src/utils/approvalMode.ts`（`isApprovalModeWidening`）
- Modify: `frontend/src/components/embed/ChatInput.vue`（按文件内位置：`:disabled="isInteractionLocked"` 的审批按钮、`toggleApprovalMenu`、`confirmUnattendedApproval`、菜单 option 按钮）
- Test: `tests/frontend/runtime_approval_mode.mjs`（node 行为测试 `isApprovalModeWidening`）+ `tests/frontend/test_runtime_approval_mode_contract.py`

- [ ] 先写行为测试（node 断言 6 组）与契约测试，并更新 `tests/frontend/test_unattended_approval_mode_contract.py` 中「交互锁关闭弹窗并拦截确认」两处。
- [ ] 实现 `isApprovalModeWidening`；ChatInput 审批按钮去掉 `isInteractionLocked` 禁用、`toggleApprovalMenu` 去锁、`confirmUnattendedApproval` 去锁；菜单项在生成中禁用非放宽项（`isApprovalModeWidening(activeApprovalMode.value, option.value)` 为 false 时 `disabled`）。
- [ ] 跑 `python -m pytest tests/frontend/test_runtime_approval_mode_contract.py tests/frontend/test_unattended_approval_mode_contract.py -q --confcutdir=tests/frontend` 与 `node tests/frontend/runtime_approval_mode.mjs`。

### Task 6: EmbedChat 生成中调用接口 + 自动确认已挂起卡片

**Files:**
- Modify: `frontend/src/utils/agentscopeSseHandlers.ts`（`PendingToolPermission.auto_confirm_modes`，`handlePermissionRequired` 抄字段）
- Modify: `frontend/src/views/EmbedChat.vue`（`@update:approval-mode` 改处理器：生成中走接口、成功后更新 config + saveRoutingSettings、扫描并自动确认）
- Modify: `frontend/src/composables/embed/useEmbedInteractiveActions.ts`（如需要，暴露/复用 `confirmPendingPermission` 已有返回）
- Test: `tests/frontend/test_runtime_approval_mode_contract.py`

- [ ] 契约测试断言：EmbedChat 处理器引用新接口路径与自动确认；`handlePermissionRequired` 抄 `auto_confirm_modes`；类型字段存在。
- [ ] 实现处理器（含失败提示、成功后才改本地、空闲路径不变）；新增 `autoConfirmPendingAfterWidening(mode)`，串行 `for ... await confirmPendingPermission(msg, true, "once")`。
- [ ] 跑契约测试。

### Task 7: 类型检查与收尾

- [ ] `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`。
- [ ] `pytest tests/ai/runtime/test_runtime_approval_mode_switch.py tests/api/v1/test_chat_runtime_approval_mode.py -q`。
- [ ] `pytest --confcutdir=tests/frontend tests/frontend/test_runtime_approval_mode_contract.py tests/frontend/test_unattended_approval_mode_contract.py -q`。
- [ ] `node tests/frontend/runtime_approval_mode.mjs`。
- [ ] 检查 `git status`，汇总改动与未跑范围。
