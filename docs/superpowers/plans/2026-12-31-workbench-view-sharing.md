# 工作台视图分享 Implementation Plan

> **For agentic workers:** Implement task-by-task. This workspace forbids the agent from running `git commit`; skip commit steps and leave changes for the user to review.

**Goal:** 让用户把工作台视图分享给指定人、部门或角色；接收人在分享中心确认保存后，得到一个归自己所有、可继续编辑的独立视图。

**Architecture:** 沿用个人技能分享的“发送时生成不可变快照，接收时落地独立副本”模式。后端拆分 `view_shares`（一次分享 + 视图快照 + 原始目标）与 `view_share_recipients`（按启用账号去重后的逐人状态）。部门按“所选部门及其全部下级部门”解析，角色按成员关系解析，发送时统一排除分享人本人并去重。接收保存通过 `WorkbenchLayoutService` 的现有校验与乐观锁写入接收人布局，视图组件 ID 冲突和同名视图一起在服务端归一化。前端增加分享弹窗、带名称确认的保存弹窗、分享中心；站内通知点击后直达工作台分享中心。

**Tech Stack:** FastAPI、SQLAlchemy 2.x Async ORM、Pydantic 2、MySQL/PostgreSQL 双迁移、Vue 3、TypeScript、Tailwind CSS、pytest、vue-tsc。

---

## File Structure

### Backend

- Create: `app/models/workbench_view_share.py`
  - `PortalWorkbenchViewShare`（批次 + 视图快照）
  - `PortalWorkbenchViewShareRecipient`（逐接收人状态）
- Create: `app/services/workbench_view_share_service.py`
  - 目标搜索、送达预览、发送、收到/发出列表、未读摘要、接受并保存
  - 纯函数：目标 ID 规范化、视图快照提取、同名视图处理、接收布局构造
- Modify: `app/api/portal/endpoints/workbench.py`
  - 新增 `GET /view-shares/targets`
  - 新增 `POST /view-shares/preview`
  - 新增 `POST /view-shares`
  - 新增 `GET /view-shares/received`
  - 新增 `POST /view-shares/received/{share_id}/accept`
  - 新增 `GET /view-shares/sent`
  - 新增 `GET /view-shares/summary`
- Modify: `app/api/portal/endpoints/management.py`
  - `delete_user` 清理两个方向的工作台视图分享及接收人记录
- Create: `db-prod/V250-create_workbench_view_shares.sql`
- Create: `db-prod-pg/V148-create_workbench_view_shares.sql`

### Frontend

- Create: `frontend/src/api/workbenchViewShare.ts`
  - API 函数、类型、纯展示辅助（状态统计、同名计算、视图结构预览所需的小函数）
- Create: `frontend/src/utils/workbenchViewShare.ts`
  - `uniqueSharedViewName`、目标标签等可被 Node 行为测试直接执行的纯函数
- Create: `frontend/src/components/workbench/WorkbenchViewShareDialog.vue`
  - 分享对象选择、搜索、附言、送达预览、发送
- Create: `frontend/src/components/workbench/WorkbenchViewShareCenterModal.vue`
  - 收到的分享 / 我发出的两个 Tab，列表、保存入口、已保存视图入口
- Create: `frontend/src/components/workbench/WorkbenchViewShareSaveDialog.vue`
  - 保存名称、同名提示、独立副本与权限说明
- Modify: `frontend/src/composables/useWorkbenchLayout.ts`
  - 暴露 `applyServerLayout(payload)`，用于接受分享后无闪烁地采用服务端返回的完整布局
- Modify: `frontend/src/views/PersonalWorkbench.vue`
  - 页头「分享中心」「分享视图」入口、接收人分享中心、分享弹窗、保存弹窗
  - 接受分享后的布局推进、摘要刷新、通知 query 参数消费
  - 编辑中 / 有未保存草稿 / 视图已满时禁用保存入口并给出原因
- Modify: `frontend/src/components/PortalNotificationBell.vue`
  - 识别 `workbench_view_share` / `workbench_view_share_result`，点击进入工作台并打开对应分享 Tab

### Tests

- Create: `tests/services/test_workbench_view_share_service.py`
- Create: `tests/api/portal/test_workbench_view_share_api.py`
- Create: `tests/test_workbench_view_shares_migration_contract.py`
- Create: `tests/frontend/test_workbench_view_share_contract.py`
- Create: `tests/frontend/workbench_view_share_helpers.mjs`
- Modify: `tests/CHECKLIST.md`（实现收尾时登记）

---

## Task 1: 数据模型与双库迁移（先写契约测试）

**Files:**
- Test: `tests/test_workbench_view_shares_migration_contract.py`
- Create: `app/models/workbench_view_share.py`
- Create: `db-prod/V250-create_workbench_view_shares.sql`
- Create: `db-prod-pg/V148-create_workbench_view_shares.sql`

**Steps:**

- [ ] 1. 写迁移契约测试，覆盖：两套迁移存在、`CREATE TABLE IF NOT EXISTS`、两张表、模型全部列、可空列（`accepted_view_id`、`responded_at`、`message`）、关键索引、MySQL `COMMENT` 与 PG `COMMENT ON`、模型表名/列集合一致、无物理外键（与部门/近期工作台表惯例一致）。
- [ ] 2. 运行 `pytest tests/test_workbench_view_shares_migration_contract.py -q`，确认因缺文件/缺模型失败。
- [ ] 3. 创建 ORM 模型：分享批次表含 `id`、`source_user_id`、`source_view_id`、`name`、`snapshot_json`、`message`、`targets_json`、`created_at`；接收人表含 `id`、`share_id`、`target_user_id`、`status`、`accepted_view_id`、`created_at`、`responded_at`；唯一索引 `share_id + target_user_id`。
- [ ] 4. 新增 MySQL V250 与 PG V148，字面字段与 ORM 一一对应；PG 用 `JSONB`、`TIMESTAMP`，MySQL 用 `JSON`、`DATETIME`；表名分别为 `portal_workbench_view_shares`、`portal_workbench_view_share_recipients`。
- [ ] 5. 重跑迁移契约测试，确认通过。

## Task 2: 服务层纯函数（快照、同名、目标合并、布局落地）

**Files:**
- Test: `tests/services/test_workbench_view_share_service.py`
- Create: `app/services/workbench_view_share_service.py`

**Steps:**

- [ ] 1. 先写失败测试，至少覆盖：
  - `normalize_target_ids` 去重、忽略非正数，并保留顺序；
  - `merge_recipient_ids` 三类取并集、排除分享人；
  - `build_share_view_snapshot` 复用 `normalize_and_validate_layout`，丢掉个人卡片 `config` 与未知字段，保留视图名/组件/span/height/hide_header；
  - `unique_shared_view_name`：空名回退“分享的视图”、截断 32 字、大小写不敏感同名递增、保持前端现有 ` 2` 后缀规则；
  - `build_accepted_layout`：追加新视图、生成唯一视图 ID、同名自动重命名、复用规范化去重组件 ID、新视图成为 active、保留 default_view_id（仍存在时）、达到 8 个视图时抛出冲突。
- [ ] 2. 运行单文件测试，确认全部因缺少函数失败。
- [ ] 3. 实现上述纯函数与异常类型 `WorkbenchViewShareNotFoundError` / `WorkbenchViewSharePermissionError` / `WorkbenchViewShareConflictError` / `WorkbenchViewShareValidationError`。快照与接收布局都必须继续走 `normalize_and_validate_layout`，不复制一份校验规则。
- [ ] 4. 重跑测试确认通过。

## Task 3: 目标解析、发送、列表与接收保存服务

**Files:**
- Modify: `app/services/workbench_view_share_service.py`
- Test: `tests/services/test_workbench_view_share_service.py`

**Steps:**

- [ ] 1. 追加失败测试，覆盖：
  - 无有效对象、超过 `MAX_SHARE_RECIPIENTS`、给自己分享时拒绝；
  - 部门子树口径：选中部门包含其下级部门；只统计启用用户；角色按 `ai_agent_user_role_relations`；三类并集去重并排除本人；
  - 发送时读取保存人已持久化布局中的指定视图（要求布局未损坏、视图存在），快照写入批次，接收人行按去重后每人一条；接收人通知和返回人数正确；
  - 发出列表统计 `saved_count` / `pending_count` / `recipients_total`，按批次倒序；收到列表含快照视图、来源人和状态；
  - 接受：只有接收人、仅 PENDING、视图数达到 8 时 409；成功时复用 `WorkbenchLayoutService.get_layout` + `save_layout` 的乐观锁，接受后返回完整 layout、`saved_view_id`、`saved_view_name`，写入接收人状态并通知分享人。
- [ ] 2. 运行测试确认红灯。
- [ ] 3. 实现 SQL 查询与服务编排。部门子树复用 `subtree_like_prefix`；目标选项返回用户/部门/角色三类字段；`preview` 与 `send` 共用同一个解析函数，避免显示人数与实际送达不一致。
- [ ] 4. 接收保存调用既有 `WorkbenchLayoutService`（`get_layout` 读取、`save_layout` 锁定并保存），不直接写布局表；处理 `WorkbenchLayoutStorageUnavailableError` / `WorkbenchLayoutConflictError` / `WorkbenchLayoutValidationError` 到分享领域异常。
- [ ] 5. 通知使用 `PortalNotificationService.create`：接收人 `category=workbench_view_share`，分享人 `category=workbench_view_share_result`，`resource_type=workbench_view_share`，`metadata.target_tab=received|sent`。
- [ ] 6. 重跑服务测试确认通过。

## Task 4: API 与删除用户清理

**Files:**
- Modify: `app/api/portal/endpoints/workbench.py`
- Modify: `app/api/portal/endpoints/management.py`
- Test: `tests/api/portal/test_workbench_view_share_api.py`

**Steps:**

- [ ] 1. 先写 API 契约测试：全部新路由注册；Pydantic 拒绝空/超长字段与非法类型；错误映射 400/403/404/409/503；成功写接口提交事务（fake db commit 被调用）；接受成功后执行 `pop_deferred_personal_actions`。
- [ ] 2. 运行测试确认失败。
- [ ] 3. 在 `workbench.py` 实现 7 个端点与请求模型，全部 `require_api_key`；写接口用异常到 HTTP 的统一转换；接受接口提交后运行延迟的个人卡片 Redis 动作。
- [ ] 4. `management.delete_user` 追加清理：按 `source_user_id` 删除批次及其接收人；按 `target_user_id` 删除接收人行；批次若已无接收人可一并清理。
- [ ] 5. 重跑 API 测试确认通过，并运行用户删除相关分享测试。

## Task 5: 前端 API、纯函数与提示

**Files:**
- Create: `frontend/src/api/workbenchViewShare.ts`
- Create: `frontend/src/utils/workbenchViewShare.ts`
- Create: `tests/frontend/workbench_view_share_helpers.mjs`
- Test: `tests/frontend/test_workbench_view_share_contract.py`

**Steps:**

- [ ] 1. 先写 Node 行为测试，固定同名命名规则与后端一致、目标类型文案、送达状态判断；再写静态契约测试固定 API 地址与导出函数。
- [ ] 2. 运行测试确认红灯。
- [ ] 3. 实现 API 模块与纯函数模块，接口地址与后端逐字对应：
  - `/api/portal/workbench/view-shares/targets`
  - `/api/portal/workbench/view-shares/preview`
  - `/api/portal/workbench/view-shares`
  - `/api/portal/workbench/view-shares/received`
  - `/api/portal/workbench/view-shares/received/{share_id}/accept`
  - `/api/portal/workbench/view-shares/sent`
  - `/api/portal/workbench/view-shares/summary`
- [ ] 4. 运行测试确认通过。

## Task 6: 工作台布局 composable 支持直接采用服务端布局

**Files:**
- Modify: `frontend/src/composables/useWorkbenchLayout.ts`
- Test: `tests/frontend/test_workbench_view_share_contract.py`

**Steps:**

- [ ] 1. 先加静态契约测试：`applyServerLayout` 已导出；只在非编辑态替换 layout；更新 revision、清历史、重建保存基线、调用 `loadReportMetrics`。
- [ ] 2. 运行测试确认红灯。
- [ ] 3. 抽取/复用加载成功后的状态接管逻辑，新增 `applyServerLayout(payload)` 并返回是否采用。身份不匹配、布局无效、编辑态返回 false；采用时取消待发保存并重置 `layoutOwnerId`。
- [ ] 4. 运行测试确认通过。

## Task 7: 三个工作台分享弹窗组件

**Files:**
- Create: `frontend/src/components/workbench/WorkbenchViewShareDialog.vue`
- Create: `frontend/src/components/workbench/WorkbenchViewShareCenterModal.vue`
- Create: `frontend/src/components/workbench/WorkbenchViewShareSaveDialog.vue`
- Test: `tests/frontend/test_workbench_view_share_contract.py`

**Steps:**

- [ ] 1. 先写组件契约测试，固定：
  - 分享弹窗有 指定人 / 部门 / 角色 三个 Tab、搜索、附言、预览人数、发送按钮和空选禁用；
  - 分享中心有 收到的分享 / 我发出的、保存按钮、已保存打开入口、空态/错误/加载重试；
  - 保存弹窗有名称输入、同名提示、独立副本/数据权限说明；disabled 原因可展示；
  - 三个组件都使用 `useWorkbenchDialogFocus`，请求异常透出后端 `detail`。
- [ ] 2. 运行测试确认失败。
- [ ] 3. 实现分享弹窗：打开时重置；按 Tab 拉取目标列表（搜索防抖、请求序号防旧覆盖）；选中结果回显；选择变化时调用 preview，人数以服务端为准；发送成功 emit `sent`，失败保留选择并提示。
- [ ] 4. 实现分享中心：`initialTab` 控制默认 Tab；收到列表展示来源、时间、附言、组件数量预览与保存/打开；发出列表展示目标 chips、送达人数、已保存/待接受进度条；接受成功 emit `accepted`（携带后端返回 layout 和新视图信息）；支持父组件传入保存禁用原因。
- [ ] 5. 实现保存弹窗：进入自动聚焦并选中名称；实时同名提示（按 `uniqueSharedViewName` 计算）；确认 emit `confirm(name)`，提交中禁用；兼容 Esc 与焦点归还。
- [ ] 6. 运行测试确认通过。

## Task 8: PersonalWorkbench 接入

**Files:**
- Modify: `frontend/src/views/PersonalWorkbench.vue`
- Test: `tests/frontend/test_workbench_view_share_contract.py`

**Steps:**

- [ ] 1. 追加失败契约测试，固定：
  - 页头仅在 `activeTab === "workbench" && !editing` 显示「分享视图」，工作台始终可入「分享中心」；
  - 分享中心显示未读角标；编辑态、保存中、可恢复本机草稿、视图已满时分别给出保存禁用原因；
  - `@sent` 后刷新摘要并提示；`@accepted` 后调用 `applyServerLayout`，失败兜底 `loadLayout`；
  - 监听 `route.query.workbench_share` 打开对应 Tab 并消费 query。
- [ ] 2. 运行测试确认失败。
- [ ] 3. 接入状态、导入组件与 API：
  - `viewShareCenterOpen` / `viewShareCenterTab` / `viewShareDialogOpen` / `shareSummary`；
  - 摘要加载函数（挂载、刷新、发送后、接受后）；
  - `canSaveSharedViewReason` 计算；
  - 页头按钮与角标。
- [ ] 4. 渲染三个弹窗，处理 `sent`、`accepted`、`close` 事件；接受后用 `applyServerLayout` 切到新视图并提示。
- [ ] 5. 编辑态、保存中、草稿恢复、满视图时禁用保存并显示原因；分享视图按钮只在非编辑态出现。
- [ ] 6. 将新弹窗纳入现有弹窗关闭/快捷键门禁，避免与现有 ConfirmModal、Escape 逻辑冲突。
- [ ] 7. 运行前端契约测试确认通过。

## Task 9: 通知入口、文档与收尾验证

**Files:**
- Modify: `frontend/src/components/PortalNotificationBell.vue`
- Modify: `tests/CHECKLIST.md`

**Steps:**

- [ ] 1. 先更新契约测试断言：通知标签“视图分享”，点击后跳转 `/dashboard/workbench?workbench_share=received|sent`。
- [ ] 2. 修改通知组件分类、标签和点击跳转。
- [ ] 3. 在 `tests/CHECKLIST.md` 登记本次需求、文件、关键口径与验证范围。
- [ ] 4. 运行：
  - `pytest tests/test_workbench_view_shares_migration_contract.py tests/services/test_workbench_view_share_service.py tests/api/portal/test_workbench_view_share_api.py -q`
  - 分享相关后端定向回归（workbench / skill share / user delete / notifications）
  - `pytest --confcutdir=tests/frontend tests/frontend -q -k "workbench or view_share or notification"`
  - `node tests/frontend/compile_vue_templates.cjs`
  - `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
  - `git diff --check`
- [ ] 5. 若本机无头浏览器可用，启动本地前端夹具验证分享弹窗、分享中心、保存弹窗在 1440/390 宽度下的交互；否则在汇报中明确未做实机验收。
- [ ] 6. 汇报改动文件、关键实现口径、测试范围、未跑项和需要执行的迁移 SQL。**不执行 `./dev.sh`、迁移 SQL 或 git commit。**
