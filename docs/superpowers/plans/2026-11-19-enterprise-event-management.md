# 企业事件管理 P0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 管理员可在界面登记事件来源、用 AI 简化映射录入、试投发布后，外部 Webhook 验签入库并**异步**派发到目标 Agent。

**Architecture:** 入站 `POST /api/v1/events/in/{source_key}` 只做验签 → 确定性映射 → 幂等落库 → Redis 入队；独立 worker 消费后复用现有 Agent 执行路径。AI 仅出现在门户「录入助手」API（样例→草案），运行时不调 LLM。配置与审计全部走门户 UI。

**Tech Stack:** FastAPI + SQLAlchemy 2 async；PostgreSQL/MySQL 双迁移；Redis list/stream 队列；Vue 3 + 既有 portal axios；平台 LLM 仅用于 mapping assist。

**规格：** `docs/superpowers/specs/2026-11-19-enterprise-event-management-design.md`  
**缺口：** `docs/architecture/event-management-capability-gap.md`

## Global Constraints

- 产品方向：企业事件驱动；管理必须界面配置。
- AI 目的：**简化用户录入**；运行时 webhook **禁止**调 LLM。
- 方案 A：HMAC-SHA256（可配头）+ 字段映射；异步派发。
- **路由两类（规格 §3.4）**：`dispatch_mode=direct` 指定 Agent 确定性执行（企业主路径，禁止把「选人分发」交给模型/subagent）；`orchestrated` 才走团主/可委派编排，用于不确定、沟通类。
- 密钥不进路由 JSON；不复用 MCP inbound 审计表；新建事件表与菜单。
- 迁移双写：`db-prod/V221-*.sql` 与 `db-prod-pg/V121-*.sql`（若落地时序号已被占用则取当时最大+1）。
- 测试：pytest 优先；前端契约测锁定路由/文案；不代跑 `./dev.sh`。

---

## 文件结构

| 文件 | 责任 |
| --- | --- |
| Create `app/models/event_ingress.py` | `EventSource` / `InboundEvent` / `EventRoute` ORM |
| Create `db-prod/V221-create-event-ingress.sql` | MySQL 表 + 索引 |
| Create `db-prod-pg/V121-create-event-ingress.sql` | PG 表 + 索引 |
| Create `app/services/events/mapping_engine.py` | 确定性映射：路径抽取、模板、ping |
| Create `app/services/events/verify.py` | HMAC-SHA256 验签 |
| Create `app/services/events/ingest_service.py` | 验签→映射→幂等写→匹配路由→入队 |
| Create `app/services/events/dispatch_queue.py` | Redis 入队/出队 API |
| Create `app/services/events/dispatch_worker.py` | 消费队列并拉起 Agent |
| Create `app/services/events/mapping_assist.py` | AI 录入助手（草案 + schema 校验） |
| Create `app/schemas/event_ingress.py` | Pydantic 请求/响应 |
| Create `app/api/v1/endpoints/event_ingest.py` | 公开 ingest |
| Create `app/api/portal/endpoints/event_ingress.py` | 来源/路由/试投/助手/事件查询 |
| Modify `app/api/v1/api.py` / portal router | 挂载路由 |
| Modify `app/services/menu_seed.py` (+ 生成迁移若项目惯例如此) | `menu:event_center` 等 |
| Create `frontend/src/views/EventSources.vue` 等 | 来源/事件/路由管理页 |
| Modify `frontend/src/router/index.ts` | 专业模式路由 |
| Create `tests/services/events/test_mapping_engine.py` 等 | 单测与 API 测 |

---

### Task 1: 映射引擎（纯函数，无 IO）

**Files:**
- Create: `app/services/events/mapping_engine.py`
- Test: `tests/services/events/test_mapping_engine.py`

**Interfaces:**
- Produces: `apply_mapping(raw: dict, spec: MappingSpec) -> list[StandardEvent]`；`MappingSpec` / `StandardEvent` 数据类或 TypedDict（`external_id`, `type`, `subject?`, `summary?`, `detail?`, `link?`）；空列表表示 ping/无事件。

- [ ] **Step 1: 写失败测试**

```python
# tests/services/events/test_mapping_engine.py
from app.services.events.mapping_engine import apply_mapping, MappingSpec

def test_nested_path_and_type_template():
    spec = MappingSpec(
        external_id="$.data.order.id",
        type_template="order.{$.data.kind}",
        subject="$.data.order.id",
        summary="$.data.note",
        ping_when={"path": "$.data.kind", "equals": "ping"},
    )
    assert apply_mapping({"data": {"kind": "ping", "order": {"id": "1"}}}, spec) == []
    ev = apply_mapping({"data": {"kind": "paid", "order": {"id": "42"}, "note": "ok"}}, spec)
    assert len(ev) == 1
    assert ev[0].external_id == "42"
    assert ev[0].type == "order.paid"
```

- [ ] **Step 2: 跑测确认失败**

Run: `.venv/bin/pytest tests/services/events/test_mapping_engine.py::test_nested_path_and_type_template -v`  
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现最小映射引擎**

实现 JSON 点路径 / 简单 `$.a.b`；`type_template` 中 `{$.path}` 替换；`ping_when` 命中返回 `[]`；`summary` 截断 200 字符。

- [ ] **Step 4: 跑测通过**

Run: `.venv/bin/pytest tests/services/events/test_mapping_engine.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/events/mapping_engine.py tests/services/events/test_mapping_engine.py
git commit -m "$(cat <<'EOF'
feat(events): add deterministic inbound mapping engine

EOF
)"
```

---

### Task 2: HMAC 验签

**Files:**
- Create: `app/services/events/verify.py`
- Test: `tests/services/events/test_verify_hmac.py`

**Interfaces:**
- Produces: `verify_hmac_sha256(*, body: bytes, headers: Mapping[str, str], secret: str, header_name: str, prefix: str | None = "sha256=") -> None`；失败抛 `EventVerifyError`。

- [ ] **Step 1: 写失败测试**（正确签名通过；错误签名抛错；使用 `hmac.compare_digest`）

- [ ] **Step 2: 跑测失败 → 实现 → 跑通 → Commit**  
  `feat(events): add HMAC-SHA256 webhook verification`

---

### Task 3: 表结构与 ORM

**Files:**
- Create: `app/models/event_ingress.py`
- Create: `db-prod/V221-create-event-ingress.sql`
- Create: `db-prod-pg/V121-create-event-ingress.sql`
- Test: `tests/models/test_event_ingress_models.py`（或项目惯用的模型/迁移契约测）

**Interfaces:**
- Produces 表：
  - `ai_event_sources`：`source_key` UNIQUE、`enabled`、`verify_header`、`secret_ref`、`mapping_spec` JSON、`mapping_draft` JSON、时间戳
  - `ai_inbound_events`：`source_key`、`external_id`、`type`、标准字段、`status`、`route_hits` JSON、`dispatch` JSON、`raw_hash`；UNIQUE(`source_key`,`external_id`)
  - `ai_event_routes`：`source_key`（可空=通配）、`type_pattern`、`dispatch_mode`（`direct`|`orchestrated`，默认 `direct`）、`target_agent_id`、`priority`、`enabled`、`prompt_template`

- [ ] **Step 1: 写迁移与 ORM，对齐规格 §3**  
- [ ] **Step 2: 本地迁移/模型 import 冒烟**  
- [ ] **Step 3: Commit** `feat(events): add event ingress tables and ORM`

---

### Task 4: Redis 派发队列

**Files:**
- Create: `app/services/events/dispatch_queue.py`
- Test: `tests/services/events/test_dispatch_queue.py`（fakeredis 或 mock `redis.redis_client`）

**Interfaces:**
- Produces: `async def enqueue_event_dispatch(event_id: str) -> None`；`async def dequeue_event_dispatch(timeout: int = 5) -> str | None`  
- Redis key：`nanzi:events:dispatch`（list BRPOP/LPUSH）；与任务锁 key 命名空间隔离。

- [ ] **Step 1–5: TDD + Commit** `feat(events): add redis queue for async event dispatch`

---

### Task 5: Ingest 服务 + 公开 API

**Files:**
- Create: `app/services/events/ingest_service.py`
- Create: `app/schemas/event_ingress.py`（ingest 响应）
- Create: `app/api/v1/endpoints/event_ingest.py`
- Modify: `app/api/v1/api.py`（include router，prefix `/events`）
- Test: `tests/api/v1/test_event_ingest.py`

**Interfaces:**
- Produces: `async def ingest_webhook(source_key, body: bytes, headers) -> IngestResult`  
  `IngestResult`: `event_id`, `duplicate: bool`, `routed: list[str]`, `queued: bool`  
- HTTP: `POST /api/v1/events/in/{source_key}` → 200 / 401

**行为要点:**
1. 加载启用中的 `EventSource`；读 secret；`verify_hmac_sha256`。  
2. `json.loads` + `apply_mapping(published mapping_spec)`；空列表 → 200 且无新事件（或 `ignored: true`，与测试锁定一致）。  
3. INSERT 遇唯一约束 → `duplicate=True`，不再入队。  
4. 匹配 `EventRoute`（type_pattern 支持尾缀 `.*`）；写 `route_hits` / status；对每个命中 `enqueue_event_dispatch`。  
5. **不**在此调用 Agent。

- [ ] **Step 1: API 测（错签 401、对签 200、重复不二次入队）**  
- [ ] **Step 2–4: 实现至绿灯**  
- [ ] **Step 5: Commit** `feat(events): add webhook ingest with idempotent enqueue`

---

### Task 6: 异步 Worker 拉起 Agent

**Files:**
- Create: `app/services/events/dispatch_worker.py`
- Modify: 应用 startup（与 `scheduler_service` / audit worker 同类钩子，如 `app/main.py` lifespan）注册后台 task  
- Test: `tests/services/events/test_dispatch_worker.py`（mock Agent 执行入口）

**Interfaces:**
- Consumes: 队列中的 `event_id`；`InboundEvent` + 路由上的 `dispatch_mode` / `target_agent_id` / `prompt_template`  
- Produces: 更新 `dispatch` 与 `status=dispatched|failed`；调用现有「指定 agent 执行」服务（实现时在 `scheduler_service.run_task` 旁或 chat 内部执行入口中选**一条**已存在、可测的路径，并在本任务注释写死函数名）

**行为要点:**
- **`direct`**：只拉起 `target_agent_id`；测试锁定「不会改写为 sys-agent-chat / 不会注入二级路由提示」。  
- **`orchestrated`**：拉起配置的编排落点（团主或已启用委派的智能体）；允许其会话内使用既有委派能力；UI/配置校验告警「目标应具备委派」。  
- 并发上限可配置（环境变量或 system_configs，默认小，如 2）。  
- 失败有限重试（例如 3 次）后 `failed`。  
- 创建的会话须走已有 early history placeholder 路径，避免长跑切走丢失。

- [ ] **Step 1–5: TDD + Commit** `feat(events): async worker dispatches inbound events to agents`

---

### Task 7: 门户管理 API（来源 / 路由 / 事件 / 试投）

**Files:**
- Create: `app/api/portal/endpoints/event_ingress.py`
- Modify: portal router include  
- Test: `tests/api/portal/test_event_ingress_portal.py`

**Endpoints（概念名，实现时保持 REST 一致）:**
- CRUD `/api/portal/event-sources`  
- 密钥轮换（一次性返回明文）  
- 映射 draft 保存 / publish  
- `POST .../dry-run`（`persist=false` 默认）  
- CRUD `/api/portal/event-routes`  
- `GET /api/portal/inbound-events` + detail  
- `POST .../inbound-events/{id}/replay`（仅 `failed`/`queued` 可重入队）

权限：先复用 admin 或新增 `element:event_source:manage`（与 Task 9 菜单一起落地亦可，本任务至少 `Depends` 管理员）。

- [ ] **Step 1–5: TDD + Commit** `feat(events): portal APIs for sources, routes, dry-run, replay`

---

### Task 8: AI 录入助手 API

**Files:**
- Create: `app/services/events/mapping_assist.py`
- Modify: portal endpoint `POST /api/portal/event-sources/{id}/mapping/assist`  
- Test: `tests/services/events/test_mapping_assist.py`（mock LLM，断言输出经 schema 校验；非法 path 丢弃）

**Interfaces:**
- Produces: `async def suggest_mapping(*, sample_headers, sample_body, user_hint: str | None) -> MappingDraft`  
- 提示词明确：生成可被 `MappingSpec` 校验的 JSON；不回显 secret；目的是**简化录入**。  
- 结果只写入 `mapping_draft`，不自动 publish。

- [ ] **Step 1–5: TDD + Commit** `feat(events): AI helper drafts mapping to simplify entry`

---

### Task 9: 菜单、路由与前端页面

**Files:**
- Modify: `app/services/menu_seed.py`（及项目要求的菜单 SQL 生成流程）  
- Modify: `frontend/src/router/index.ts`  
- Create: `frontend/src/views/EventSources.vue`、`EventSourceDetail.vue`、`InboundEvents.vue`（可按现有 TaskCenter / McpServiceDesk 密度拆分）  
- Create: `frontend/src/api/eventIngress.ts`（若项目有 api 模块惯例）  
- Test: `tests/frontend/test_event_center_contract.py`（锁菜单 code、关键文案「AI 录入」「试投」「发布」、ingest URL 展示）

**UI 要点:**
- 来源列表 / 详情：复制 ingest URL、验签头、密钥轮换、映射表单、**AI 简化录入**按钮、试投、发布。  
- 路由表：来源 + type 模式 + **派发模式（指定智能体执行 / 编排协作）** → Agent 选择器；默认「指定智能体执行」。  
- 事件中心：状态筛选、详情、失败重放。  
- 文案避免「智能翻译每条事件」；按钮可用「根据样例填写」。

- [ ] **Step 1: 契约测试先锁结构**  
- [ ] **Step 2: 菜单 + 路由**  
- [ ] **Step 3: 页面最小可用**  
- [ ] **Step 4: 契约绿灯**  
- [ ] **Step 5: Commit** `feat(events): event center UI for sources, routes, and logs`

---

### Task 10: CHECKLIST 与联调脚本

**Files:**
- Modify: `tests/CHECKLIST.md`  
- Create: `docs/architecture/event-management-p0-verify.md`（curl 验签样例 + 界面点击路径，短）

- [x] **Step 1: 登记 CHECKLIST 一行（范围、测数、验收口径）**  
- [x] **Step 2: 手写 verify 文档：错签 401、对签入队、AI 草案不自动发布**  
- [x] **Step 3: Commit** `docs(events): checklist and verify notes for event ingress P0`

---

## Spec 覆盖自检

| 规格要点 | 任务 |
| --- | --- |
| 标准事件 + 去重 | Task 3, 5 |
| HMAC 验签 | Task 2, 5 |
| 确定性映射 | Task 1, 5 |
| 异步派发 | Task 4, 6 |
| 路由 + direct/orchestrated 两模式 | Task 3, 5, 6, 7, 9 |
| AI 简化录入（仅配置态） | Task 8, 9 |
| 试投 / 发布 | Task 7, 9 |
| 事件列表 / 重放 | Task 7, 9 |
| 管理 UI + 菜单 | Task 9 |
| 不跑 LLM 于 webhook 热路径 | Task 5/6 禁止调用 assist；Task 8 仅 portal |

---

## 执行交接

Plan complete and saved to `docs/superpowers/plans/2026-11-19-enterprise-event-management.md`. Two execution options:

**1. Subagent-Driven (recommended)** — 每个 Task 派一个新子代理，任务间审查  
**2. Inline Execution** — 本会话按 executing-plans 连续做并设检查点  

Which approach?
