# 内部预审设计：事件自带执行人，按 request_key 幂等

**日期**：2026-12-04  
**状态**：已实现。本地 PostgreSQL 已执行 V155；MySQL V255 未执行。集成 Key 只在本机环境。  
**契约来源**：picc `docs/superpowers/handoffs/2026-12-04-nanzi-internal-precheck-handoff.md`  
**已和 picc 对齐的口径**：见本文第 4–6 节（状态 `needs_review`、错误码、哈希字段、能力表）

---

## 1. 目标

picc 后台 worker 用一把集成 API Key 创建差旅预审，并按 `request_key` 取回同一条事件的结论。执行身份是这条事件上的任务主体，不是事件来源上那个共享负责人。

旧的 `POST /api/portal/apps/approval/trial-runs` 与 `GET .../review/latest` 保留给旧客户端。新 worker 不走它们。

## 2. 不做

- 不做新的任务中心页面，也不做通用权限平台。
- 不在事件正文、`detail`、`dispatch` 里存 OIDC、API Key 或密码。
- 不让外部 HMAC 入站报文声明可信执行人。
- 不删除 `trial-runs`。
- 不承诺大模型对同一把键只计算一次。承诺的是同一把键对应同一条持久事件。

## 3. 数据

在 `ai_inbound_events` 增加可空列。内部创建时必须写全；旧事件留空。

| 列 | 类型 | 说明 |
|---|---|---|
| producer_user_id | BIGINT NULL | 集成 Key 解析出的用户 |
| executor_user_id | BIGINT NULL | 校验后的任务主体 |
| task_uuid | CHAR(36) NULL | picc 任务 |
| request_key | CHAR(64) NULL | 派发幂等键，64 位小写 hex |
| source_task_key | CHAR(64) NULL | 源关系键 |
| request_payload_hash | CHAR(64) NULL | 规范业务参数 SHA-256 |
| review_generation | INT NULL | 预审轮次 |

新增 `UNIQUE(producer_user_id, request_key)`，约束名 `uk_inbound_event_producer_request`。保留 `source_key + external_id`。PostgreSQL 与 MySQL 的唯一约束都允许多个 NULL，旧行不受影响。

迁移：`db-prod/V255-internal-precheck-event-columns.sql`，`db-prod-pg/V155-internal-precheck-event-columns.sql`。只新增 SQL，不改已有迁移，不直接改库。

内部事件的 `external_id` 使用 `request_key`，从而原有来源唯一约束也能挡住同一来源的重复键。`id` 使用 `uuid.uuid4()` 的标准 UUID。

## 4. 接口

基路径与门户一致。只接受请求头 `X-API-Key`，且该值必须等于配置项 `PICC_INTEGRATION_API_KEY`，并经现有 `AuthService.verify_api_key` 解析出启用用户。这个用户就是 `producer_user_id`。

| 调用方式 | 结果 |
|---|---|
| 无 Key / Key 无效 | 401 |
| Cookie 会话，或 Key 有效但不是这把集成 Key | 403 |
| 集成 Key | 进入业务校验 |

### 4.1 `POST /api/portal/apps/approval/internal/prechecks`

请求字段与交接文档第 3.1 节相同。`owner_user_id` 是数字字符串。成功体至少包含：

`task_uuid`、`owner_user_id`、`request_key`、`review_generation`、`source_task_key`、`run_id`、`event_id`、`status`、`review_content`、`error_code`。

`run_id` 固定等于 `event_id`。不再使用进程内 `tr_` run。`event_id` 禁止 `tr_`、`case_` 或纯数字。

| 条件 | 结果 |
|---|---|
| `owner_user_id` 不是启用用户（`ai_agent_users.status = 1`） | 422，`error_code=owner_invalid` |
| `capability_key` 不在第 5 节映射表 | 422，`error_code=capability_unsupported` |
| `travel_expense` 缺少 `source_ref.flow_id` | 422，`error_code=capability_unsupported` |
| 同 producer + 同 `request_key` + 哈希相同 | 200，返回已有事件 |
| 同 producer + 同 `request_key` + 哈希不同 | 409，`error_code=payload_conflict` |
| 并发插入撞上唯一键 | 回读胜出的那一行；哈希相同则 200，不同则 409 |

### 4.2 `GET /api/portal/apps/approval/internal/prechecks/{request_key}`

只返回当前集成身份创建的事件。没有则 404，`error_code=not_found`。执行中、待核对都返回 200，不把超时当成不存在。

### 4.3 状态映射

库内状态不新增枚举。对外状态由库状态推导：

| 库状态 | 对外 status | review_content |
|---|---|---|
| `received` / `queued` / `routed` | `pending` | null |
| `dispatching`，且未超过 `EVENT_DISPATCH_STALE_S` | `running` | null |
| `dispatching`，且 `updated_at` 早于该阈值 | `needs_review` | null |
| `dispatched` 且能解析出完整结论卡 | `succeeded` | 结论卡 |
| `failed` / `unmatched`，或 `dispatched` 但解析不出卡 | `failed` | null |

`needs_review` 不是失败，也不是 404。picc 用原 `request_key` 继续查。

### 4.4 哈希

SHA-256 的输入是下面字段的规范 JSON（键排序、无空白、UTF-8），不含令牌：

`capability_key`、`review_generation`、`owner_user_id`（整数）、`task_uuid`、`source_ref.source_system`、`source_ref.request_id`、`source_ref.source_task_key`、`source_ref.workflow_id`、`source_ref.node_id`、`source_ref.flow_id`。

缺省的 `node_id` / `flow_id` 写入 JSON `null`。轮次变化必须换新的 `request_key`，否则 409。

## 5. 能力映射

| capability_key | source_key | event type | agent |
|---|---|---|---|
| `travel_apply` | `approval-travel-review` | `approval.travel_review` | 该来源已发布路由上的智能体 |
| `travel_expense` | `approval-travel-expense-review` | `approval.travel_expense_review` | 该来源已发布路由上的智能体 |

创建时复用现有来源与路由，只把 `route_hits` 指到该来源已启用的主路由，然后入队。不新建来源，也不改来源上的 `owner_user_id`。空能力、人工能力、未知能力一律拒绝。

`detail` 只放 `source_ref` 与 `capability_key`、`review_generation`、`task_uuid`。不放 OIDC。

## 6. 派发与回收

`dispatch_worker` 处理带 `executor_user_id` 的事件时，执行身份只用这个用户。用户不存在或 `status != 1`：事件记 `failed`，`error_code` 落在 `dispatch.error`，不读取 `EventSource.owner_user_id`。

没有 `executor_user_id` 的旧事件保持今天的行为：用来源负责人，负责人无效则拒绝派发。

回收：

- `reclaim_stale_queued`：内部事件如果仍是 `queued` 且确认未开始，重启后可以继续入队。
- `reclaim_stale_dispatching`：跳过 `request_key` 非空的事件。这些事件留在 `dispatching`，查询映射为 `needs_review`，不自动再跑 Agent。
- 外部 HMAC 事件的两类回收保持现状。

取数若需要个人 OIDC，只使用该 `executor_user_id` 已绑定的令牌。不读取全局 `KSYUN_OA_PORTAL_OIDC_AUTH`，也不使用请求头里另一个人的 `Oidc-Authorization`。本接口不接收 OIDC 头。当前环境若只有全局个人令牌，内部预审会在取数处失败，而不会拿别人的令牌跑完。

## 7. 配置

`PICC_INTEGRATION_API_KEY` 写入 `app/core/config.py`、`env.example`、`docker/env.example`。开发环境留空时，内部接口返回 503，避免误用任意用户 Key。真值不进仓库、不进聊天。交给 picc 的环境变量名仍是 `SAC_NANZI_INTEGRATION_API_KEY`。

## 8. 测试

契约测试放在 `tests/api/portal/test_internal_precheck.py`，不连真实库时用假会话覆盖创建与鉴权。派发身份与回收用 `tests/services/events/test_dispatch_worker.py` 的现有假事件风格补用例。

必须覆盖交接文档第 7 节：

- Cookie 或普通用户 Key 调 POST/GET → 403；无 Key / 坏 Key → 401
- 集成 Key 为用户 A、B 创建，事件 `executor_user_id` 分别为 A、B
- 同键重放返回同一 `event_id`；改 capability 或 `source_ref` → 409
- 无效 `owner_user_id` → `owner_invalid`
- 未知 capability 不创建出差事件
- 内部事件缺执行人或执行人停用时 worker 不跑，且不读来源负责人
- `dispatching` 超时不进入 `reclaim_stale_dispatching`；按 `request_key` 仍能查到，状态为 `needs_review`
- `event_id` 是 UUID；`dispatched` 且有结论卡时 `succeeded`
- 创建路径不读取全局 OIDC 环境变量

交付时更新 `tests/CHECKLIST.md` 顶部一行。
