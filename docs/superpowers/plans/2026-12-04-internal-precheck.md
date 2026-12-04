# 内部预审 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal：** picc 用集成 API Key 按 `request_key` 创建并查询预审事件，执行身份是事件上的 `executor_user_id`。

**Architecture：** 在现有 `ai_inbound_events` 上增加可空关联列，新门户路由只接受集成 Key。创建时复用出差/报销来源的已有路由并入队。派发 worker 见到 `executor_user_id` 就只用它；`dispatching` 超时回收跳过这类事件。

**Tech Stack：** Python 3.11、FastAPI、SQLAlchemy 2、PostgreSQL 与 MySQL 各一份新增迁移、pytest。

## Global Constraints

- 路径固定为 `POST/GET /api/portal/apps/approval/internal/prechecks`，无额外前缀。
- `event_id` 是 `uuid.uuid4()` 字符串。`run_id` 等于 `event_id`。
- 对外状态只有 `pending`、`running`、`succeeded`、`failed`、`needs_review`。
- 错误码只有 `owner_invalid`、`capability_unsupported`、`payload_conflict`、`not_found`。
- 哈希字段与能力映射以 `docs/superpowers/specs/2026-12-04-internal-precheck-design.md` 第 4.4、第 5 节为准。
- 不改 `EventSource.owner_user_id`，不删除 `trial-runs`，不把 OIDC 或 API Key 写入事件正文。
- `PICC_INTEGRATION_API_KEY` 真值不进仓库。
- 迁移只新增 `db-prod/V255-internal-precheck-event-columns.sql` 与 `db-prod-pg/V155-internal-precheck-event-columns.sql`。
- 测试不连库的文件打 `pytestmark = pytest.mark.no_infrastructure`。
- 功能交付时在 `tests/CHECKLIST.md` 表头下新增一行。

---

### Task 1: 事件表列与模型

**Files:**
- Create: `db-prod/V255-internal-precheck-event-columns.sql`
- Create: `db-prod-pg/V155-internal-precheck-event-columns.sql`
- Modify: `app/models/event_ingress.py`
- Test: `tests/services/events/test_internal_precheck_model.py`

**Interfaces:**
- Consumes: 现有 `InboundEvent`
- Produces: `InboundEvent.producer_user_id`、`executor_user_id`、`task_uuid`、`request_key`、`source_task_key`、`request_payload_hash`、`review_generation`

- [ ] **Step 1: Write the failing test**

```python
def test_inbound_event_has_internal_precheck_columns():
    from app.models.event_ingress import InboundEvent
    table = InboundEvent.__table__
    for name in (
        "producer_user_id",
        "executor_user_id",
        "task_uuid",
        "request_key",
        "source_task_key",
        "request_payload_hash",
        "review_generation",
    ):
        assert name in table.c
    names = {c.name for c in table.constraints}
    assert "uk_inbound_event_producer_request" in names
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/services/events/test_internal_precheck_model.py -q`  
Expected: FAIL，`producer_user_id` 不在列里。

- [ ] **Step 3: Add nullable columns and the unique constraint**

MySQL 与 PostgreSQL 都 `ADD COLUMN` 上述字段，并 `ADD CONSTRAINT uk_inbound_event_producer_request UNIQUE (producer_user_id, request_key)`。模型列与设计第 3 节类型一致，全部 `nullable=True`。

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/services/events/test_internal_precheck_model.py -q`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add db-prod/V255-internal-precheck-event-columns.sql db-prod-pg/V155-internal-precheck-event-columns.sql app/models/event_ingress.py tests/services/events/test_internal_precheck_model.py
git commit -m "feat(events): 入站事件增加内部预审关联列"
```

### Task 2: 哈希、能力映射与对外状态

**Files:**
- Create: `app/services/approval/internal_precheck.py`
- Test: `tests/services/approval/test_internal_precheck_contract.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `payload_hash(body: Mapping) -> str`
  - `resolve_capability(capability_key: str, source_ref: Mapping) -> CapabilityRoute`
  - `CapabilityRoute`：`source_key`、`event_type`
  - `public_status(event) -> str`
  - `InternalPrecheckError(status_code: int, error_code: str, message: str)`

- [ ] **Step 1: Write the failing test**

覆盖：同一 body 哈希稳定；只改 `review_generation` 则哈希变化；`travel_expense` 无 `flow_id` 抛 `capability_unsupported`；`manual` 同样抛该错误；`queued` → `pending`；`dispatching` 且 `updated_at` 早于阈值 → `needs_review`；`dispatched` → `succeeded`。

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/services/approval/test_internal_precheck_contract.py -q`  
Expected: FAIL，模块不存在。

- [ ] **Step 3: Implement the pure functions**

映射表与哈希字段按设计第 4.4、第 5 节，不读取环境变量，不访问数据库。

- [ ] **Step 4: Run test to verify it passes**

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(approval): 内部预审的能力映射、哈希与对外状态"
```

### Task 3: 创建与按键查询

**Files:**
- Modify: `app/services/approval/internal_precheck.py`
- Test: `tests/services/approval/test_internal_precheck_contract.py`

**Interfaces:**
- Consumes: Task 2 的哈希与能力映射；`InboundEvent`；现有 `enqueue_event_dispatch`
- Produces:
  - `async create_or_replay(session, *, producer_user_id: int, body: Mapping) -> InboundEvent`
  - `async get_by_request_key(session, *, producer_user_id: int, request_key: str) -> InboundEvent`

- [ ] **Step 1: Write the failing test**

用假 session 或 sqlite 不可用时，直接单测服务函数的分支：无效 owner 在查用户函数返回 None 时抛 `owner_invalid`；同键同哈希返回原事件且不第二次入队；同键不同哈希抛 409；唯一约束冲突后回读胜出行。用户查询做成可注入参数 `load_user`，测试不连开发库。

- [ ] **Step 2: Run test to verify it fails**

Expected: FAIL，`create_or_replay` 未定义。

- [ ] **Step 3: Implement create and get**

`load_user` 默认读 `ai_agent_users`，只接受 `status == 1`。新建事件时 `source_key` / `type` 来自 `CapabilityRoute`，`external_id = request_key`，`route_hits` 取该来源当前启用主路由的 id，然后 `enqueue_event_dispatch`。不修改来源 `owner_user_id`。`detail` 只含设计第 5 节允许的字段。

- [ ] **Step 4: Run test to verify it passes**

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(approval): 按 request_key 创建或重放内部预审"
```

### Task 4: 集成 Key 接口

**Files:**
- Modify: `app/core/config.py`
- Modify: `env.example`
- Modify: `docker/env.example`
- Modify: `app/api/portal/endpoints/smart_approval.py`
- Test: `tests/api/portal/test_internal_precheck.py`

**Interfaces:**
- Consumes: `PICC_INTEGRATION_API_KEY`；Task 3 的两个函数
- Produces: 第 4 节两个路由。依赖 `require_picc_integration` 只认头里的集成 Key。

- [ ] **Step 1: Write the failing test**

沿用 `tests/api/portal/test_smart_approval.py` 的 `ASGITransport`。断言：

- 无头 → 401
- Cookie `portal_session` → 403
- 普通用户 Key → 403
- 集成 Key 且服务返回事件 → 200，`event_id` 为 UUID，`run_id == event_id`
- 服务抛 `payload_conflict` → 409
- 配置为空 → 503
- `smart_approval.py` 的内部预审处理函数源码不出现 `KSYUN_OA_PORTAL_OIDC_AUTH` 与 `Oidc-Authorization`

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/api/portal/test_internal_precheck.py -q`  
Expected: FAIL，404。

- [ ] **Step 3: Add the routes**

比较 Key 用 `hmac.compare_digest`。先看 `request.state.credential_source == "header"`，否则 403。成功响应字段与设计第 4.1 节一致。GET 查不到返回 404。

- [ ] **Step 4: Run test to verify it passes**

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(approval): 开放仅集成 Key 可调用的内部预审接口"
```

### Task 5: 派发身份与停止内部事件的超时重排

**Files:**
- Modify: `app/services/events/dispatch_worker.py`
- Test: `tests/services/events/test_dispatch_worker.py`

**Interfaces:**
- Consumes: `InboundEvent.executor_user_id`、`request_key`
- Produces: 内部事件派发用户等于执行人；`reclaim_stale_dispatching` 不收 `request_key` 非空的行

- [ ] **Step 1: Write the failing test**

两个用例：

- 事件 `executor_user_id=42`，来源 `owner_user_id=7`。断言 `run_event_agent` 收到的 `owner_user_id` 是 42。
- 执行人停用。断言不调用 `run_event_agent`，事件 `failed`，错误文本包含执行人无效。
- `reclaim_stale_dispatching` 的输入里一条外部 `dispatching`、一条带 `request_key` 的 `dispatching`。只有外部那条被改回 `queued` 并入队。
- `reclaim_stale_queued` 对带 `request_key`、已超时且不在 Redis 的 `queued` 事件仍然入队。

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/services/events/test_dispatch_worker.py -q -k "executor or internal_dispatching"`  
Expected: FAIL

- [ ] **Step 3: Implement the identity switch and the reclaim skip**

在读取来源负责人之前：若 `executor_user_id` 有值，校验该用户 `status == 1`，用该 id 调用 `resolve_event_dispatch_user_info`。无效则 `_persist_dispatch(..., status="failed")` 并返回。`reclaim_stale_dispatching` 遇到 `request_key` 非空则 `continue`。`reclaim_stale_queued` 不排除内部事件。

- [ ] **Step 4: Run test to verify it passes**

Expected: PASS。再跑 `tests/services/events/test_dispatch_worker.py -q`，原有回收用例仍绿。

- [ ] **Step 5: Commit**

```bash
git commit -m "fix(events): 内部预审用执行人派发，超时不再自动重排"
```

### Task 6: 登记验收

**Files:**
- Modify: `tests/CHECKLIST.md`

- [ ] **Step 1: Run the focused suites**

```bash
.venv/bin/python -m pytest tests/services/events/test_internal_precheck_model.py tests/services/approval/test_internal_precheck_contract.py tests/api/portal/test_internal_precheck.py tests/services/events/test_dispatch_worker.py -q
```

Expected: 全部 PASS。

- [ ] **Step 2: Add the checklist row**

在表头说明下方新增一行，标题「内部预审按执行人派发（Internal Precheck By Executor）」，写明迁移版本、接口路径、定向 pytest 命令与通过数。状态写已改。注明未跑全量。

- [ ] **Step 3: Commit**

```bash
git commit -m "docs(test): 登记内部预审验收"
```
