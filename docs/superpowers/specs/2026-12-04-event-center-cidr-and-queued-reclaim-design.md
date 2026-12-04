# 事件中心内网 P0 优化设计：IP 策略支持 CIDR 与 queued 孤儿自动补队

**日期**：2026-12-04  
**状态**：已实现（后端 + 前端 + 单测 + 验收清单已落地；`test_dispatch_worker.py` 待本地 `.venv` 补充实跑）

---

## 1. 背景与目标

针对内网部署场景，事件中心本次落地两项 P0 可靠性与易用性修复：

1. **IP 策略支持标准 IPv4 CIDR 网段**：内网服务通常部署在 K8s Pod、容器网络或部门 VLAN 中，出口 IP 为 `/16`、`/22`、`/24` 等非整段子网。此前仅支持单 IP 与段尾 `*` 通配，管理员容易被迫回退成 `0.0.0.0` 全放行。
2. **`queued` 孤儿事件后台自动补队**：`ingest_webhook` 先落库 `commit` 再执行 `enqueue_event_dispatch`。内网遇到 Redis 重启或短时抖动时，事件可能停留在 `status='queued'` 但不在 Redis 队列中，只能依赖外部重试或人工点击「重放」。

---

## 2. 方案一：IP 策略支持标准 IPv4 CIDR 网段

### 2.1 后端实现（`app/services/events/ip_policy.py`）

- 引入 Python 标准库 `ipaddress`。
- **`_validate_pattern(pattern)`**：
  - 保留 `0.0.0.0` 全放行哨兵与 `a.b.c.*` / `a.b.*.*` 等段尾通配向后兼容。
  - 当 `pattern` 包含 `/` 时，使用 `ipaddress.IPv4Network(pattern, strict=False)` 校验并归一化为 `str(net)`（例如 `10.20.1.5/16` 归一化为 `10.20.0.0/16`）；非法网段、掩码越界或 IPv6 均抛出 `ValueError`。
- **`_pattern_matches(pattern, client_ip)`**：
  - 当 `pattern` 包含 `/` 时，校验 `ipaddress.IPv4Address(client_ip) in ipaddress.IPv4Network(pattern, strict=False)`。
  - 原有 `0.0.0.0` 与 `*` 通配匹配逻辑不变。

### 2.2 前端校验与交互（`frontend/src/views/EventSourceDetail.vue`）

- 更新 `validateIpPolicyPattern(pattern: string)`，放开标准 IPv4 CIDR（`a.b.c.d/0..32`，校验四段 `0..255` 及前缀长度 `0..32`）。
- 更新输入框占位符为 `如 10.20.0.0/16、10.10.*.* 或 1.2.3.4`。
- 更新帮助文案为 `支持单 IP、CIDR（如 10.20.0.0/16）、10.10.*.*、0.0.0.0 放行全部 IPv4。`。

### 2.3 测试覆盖（`tests/services/events/test_ip_policy.py`）

- 新增 `test_cidr_matching_and_order`：验证 `/16`、`/22` 网段匹配、主机位自动归一化及与 `deny` / `allow` 规则顺序组合。
- 新增 `test_normalize_rejects_bad_cidr`：验证非法掩码（如 `/33`）、非法网段及 IPv6 CIDR 被拒绝。

---

## 3. 方案二：`queued` 孤儿事件后台自动补队

### 3.1 Redis 队列探测（`app/services/events/dispatch_queue.py`）

- 新增 `list_queued_event_ids() -> set[str] | None`：
  - `redis_mod.redis_client` 为 `None` 时返回 `None`（区分「Redis 不可用」与「队列为空」）。
  - 否则通过 `await client.lrange(DISPATCH_QUEUE_KEY, 0, -1)` 返回当前队列中的全部 `event_id` 集合。

### 3.2 Worker 启动与周期补队（`app/services/events/dispatch_worker.py`）

- 新增 `_queued_stale_after_s() -> int`：读取环境变量 `EVENT_QUEUED_STALE_S`，默认 `60` 秒，下限保护 `10` 秒。
- 新增 `reclaim_stale_queued(*, stale_after_s: int | None = None) -> int`（无需改表结构）：
  1. 调用 `list_queued_event_ids()`，若返回 `None`（Redis 不可用）则直接跳过并返回 `0`。
  2. 查询 `InboundEvent` 中 `status == "queued"` 的记录，过滤条件：
     - 必须有命中路由（`route_hits` 非空）；
     - 不在本进程在飞集合 `_in_flight_event_ids` 中；
     - 不在 Redis 待派发集合 `queued_in_redis` 中；
     - `updated_at` 为空或早于 `utcnow() - stale_after_s`。
  3. 刷新候选记录的 `updated_at = now` 并 `commit`（避免下一巡检周期重复扫描同一批刚补队的事件），随后逐条调用 `enqueue_event_dispatch(eid)`。
- 接入 `dispatch_worker_loop()`：
  - Worker 启动时执行一次 `reclaim_stale_queued()`。
  - 主循环每 `60.0` 秒（`queued_reclaim_every_s`）周期执行一次 `reclaim_stale_queued()`。

### 3.3 测试覆盖（`tests/services/events/test_dispatch_worker.py`）

- 新增 `test_reclaim_stale_queued_only_orphans`：验证仅对超时、有路由、不在 Redis 且不在飞的 `queued` 事件补队，跳过未超时、已在队列、在飞及无路由事件。
- 新增 `test_reclaim_stale_queued_skips_when_redis_unavailable`：验证 Redis 不可用时安全跳过。

---

## 4. 验证与交付记录

- `tests/services/events/test_ip_policy.py`：**10 passed**
- `tests/frontend/test_event_center_contract.py` + `tests/frontend/test_event_center_integration_help_contract.py`：**26 passed**
- 前端类型检查（`npm run typecheck` / `vue-tsc -b`）：**exit 0**
- `tests/CHECKLIST.md`：已新增本次交付记录。
- **待本地补充运行**：因沙箱 Python 3.14 与 `.venv` Python 3.11 C 扩展不兼容且 `.venv` 解释器路径受限，需在本地终端执行：
  ```bash
  .venv/bin/python -m pytest tests/services/events/test_dispatch_worker.py tests/services/events/test_dispatch_queue.py -q
  ```
