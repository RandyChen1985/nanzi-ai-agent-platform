# Event Dispatch Dynamic Concurrency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (or executing-plans). Steps use checkbox (`- [ ]`) syntax. **Do not `git commit` unless the user explicitly asks.**

**Goal:** 进程内按 Redis 队列积压动态提高事件派发并发（方案 A），重试仍占同一槽；终态 CAS 防 reclaim 覆盖。

**Architecture:** 单 dispatcher 协程 + 在飞 Task 集；`target` 由 `LLEN` 与 env 上限驱动；`process_inbound_event` 内部重试不变。

**Tech Stack:** Python 3.11 asyncio、既有 Redis BRPOP/LPUSH、SQLAlchemy claim。

**Spec:** `docs/superpowers/specs/2026-11-26-event-dispatch-dynamic-concurrency-design.md`

---

## File map

| File | Responsibility |
|------|----------------|
| `app/services/events/dispatch_concurrency.py` | **新增** 纯函数：读 env、由 queue_len / idle 算 target |
| `app/services/events/dispatch_queue.py` | 新增 `dispatch_queue_length()` |
| `app/services/events/dispatch_worker.py` | 弹性 loop、在飞集、终态 CAS |
| `env.example` / `docker/env.example` | 新 env 说明 |
| `tests/services/events/test_dispatch_concurrency.py` | **新增** 无库单测 |
| `tests/services/events/test_dispatch_worker_concurrency.py` | **新增** mock 并行/重试/claim |
| `tests/CHECKLIST.md` | 登记 |

---

### Task 1: 纯逻辑 `dispatch_concurrency` + 单测

**Files:**
- Create `app/services/events/dispatch_concurrency.py`
- Create `tests/services/events/test_dispatch_concurrency.py`

- [ ] 实现配置读取与 `compute_target_concurrency(queue_len, *, current_target, in_flight, idle_for_sec, now 可选)` 符合 spec §3
- [ ] `pytestmark = no_infrastructure`；覆盖：默认 1、积压抬升、封顶 MAX、DYNAMIC=0 固定 MAX、空闲降档每周期最多 -1
- [ ] `.venv/bin/python -m pytest tests/services/events/test_dispatch_concurrency.py -q`

---

### Task 2: 队列长度 API + env 文档

**Files:**
- Modify `app/services/events/dispatch_queue.py`
- Modify `tests/services/events/test_dispatch_queue.py`（或同目录新测）
- Modify `env.example`, `docker/env.example`

- [ ] `async def dispatch_queue_length() -> int`（Redis LLEN；client 空则 0）
- [ ] 文档化 `EVENT_DISPATCH_DYNAMIC` / `CONCURRENCY_MAX` / `SCALE_STEP` / `IDLE_DOWNGRADE_SEC`
- [ ] 跑相关 pytest

---

### Task 3: Worker 弹性 loop + 终态 CAS + 行为测

**Files:**
- Modify `app/services/events/dispatch_worker.py`
- Create `tests/services/events/test_dispatch_worker_concurrency.py`

- [ ] `_persist_dispatch` 终态改为仅 `status=='dispatching'` 时更新（CAS）；rowcount=0 打日志
- [ ] `dispatch_worker_loop`：按 target 控制取件；`create_task` 跑 `process_inbound_event`；finally 从在飞集移除
- [ ] 满槽不 BRPOP（短睡），避免取出来却无处跑
- [ ] stop：停取件并 await 在飞（超时 cancel）
- [ ] 测试：MAX=1 无重叠；积压可并行；重试期间 in_flight 不降；重复 id claim 失败放槽；CAS 失败不覆盖
- [ ] `.venv/bin/python -m pytest tests/services/events/test_dispatch_concurrency.py tests/services/events/test_dispatch_queue.py tests/services/events/test_dispatch_worker_concurrency.py -q`

---

### Task 4: CHECKLIST

- [ ] `tests/CHECKLIST.md` 表头下新增一行（中文标题 + 英文短名、验证命令与 passed 数）
