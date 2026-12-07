# 事件派发动态并发（队列积压驱动）设计

日期：2026-11-26  
状态：已认可，实现中  
范围：`app/services/events/dispatch_worker.py` + `dispatch_queue.py` + env 配置；不改入站 HTTP、不拆分差旅独立队列。

## 1. 背景与目标

现状：每个 API 进程 lifespan 只起 **一条** `BRPOP → await process_inbound_event` 循环。入站可快速积压，但消费全局串行；差旅 Agent 单次常 2～4 分钟，会堵住后续所有事件。

目标：

1. **按 Redis 队列积压动态提高**进程内可并行处理的事件数（有硬上限）。
2. 空闲时 **缓慢降回**默认并发，不打断在飞任务。
3. **重试语义明确**：不因并发引入重复跑、丢重试、或重试把槽位永久占满。
4. 关闭动态或 `MAX=1` 时行为与今天一致。

非目标（本期不做）：按事件类型拆队列、K8s HPA、独立 dispatch 进程、HTTP 内联跑 Agent、无限自动扩容。

## 2. 方案选定：进程内弹性槽位（A）

```
┌─ dispatcher（单协程）─────────────────────────────┐
│  loop:                                              │
│    1) refresh_target_concurrency(queue_len)         │
│    2) 若 in_flight < target：BRPOP 取一条           │
│       否则短睡 / 只做 LLEN 观测，不取件              │
│    3) create_task(run_one(event_id))                │
│       run_one = acquire 语义上的槽 → process → 释放  │
└─────────────────────────────────────────────────────┘
```

要点：

- **取件仍单循环**，避免多路 BRPOP 空转与启停抖。
- **真正并行**靠在飞 `asyncio.Task` 集合；目标并发 `target ∈ [1, MAX]`。
- 多 Uvicorn / 多机实例：各有自己的 dispatcher；**同一 `event_id` 靠现有 DB claim（`queued→dispatching`）互斥**，与今日一致。

## 3. 积压 → 目标并发

| 项 | 口径 |
|---|---|
| 主信号 | `LLEN nanzi:events:dispatch` |
| 默认 `target` | `1` |
| 上限 | env `EVENT_DISPATCH_CONCURRENCY_MAX`（建议默认 `4`，本地可 `2`） |
| 开关 | `EVENT_DISPATCH_DYNAMIC=0/false/off` 则固定 `target=min(1, MAX)` 或固定 `MAX`（见下） |
| 加码 | 建议：`target = clamp(1 + queue_len // SCALE_STEP, 1, MAX)`，`SCALE_STEP` 默认 `2`（积压 0→1，2→2，4→3…） |
| 减码 | **不立刻**按公式砍到公式值：仅当 `queue_len==0` 且持续 `IDLE_DOWNGRADE_SEC`（默认 30s）且 `in_flight < target` 时，`target = max(1, target-1)`；或公式值更低时逐步逼近（每观测周期最多 -1） |
| 观测周期 | 与 BRPOP 超时同量级即可（取件前算一次）；空槽等待时也可每 N 秒 LLEN |

`EVENT_DISPATCH_DYNAMIC=0` 时：`target = EVENT_DISPATCH_CONCURRENCY_MAX`（若只想完全旧行为，设 `MAX=1`）。

## 4. 重试（必须说清）

### 4.1 现状（保持）

`process_inbound_event` 内部对 Agent 调用最多 `MAX_DISPATCH_ATTEMPTS=5`，失败间隔 `0.05 * attempt` 秒，**同一次调用栈内重试**（抛异常或返回 `error` 均计次），成功/`awaiting`/满额 `failed` 后才 `_persist_dispatch`。

### 4.2 并发下的硬约束

1. **同一 `event_id` 的整段重试占用同一个并发槽**  
   - 从 claim 成功到终态（`dispatched` / `awaiting` / `failed`）期间，该任务一直算 `in_flight`。  
   - **禁止**在 attempt 之间把事件重新 `LPUSH` 再领一个新槽——否则并发下易出现：未终态又被另一 task 看到队列里的同一 id（即便 claim 挡住，也会空转占 BRPOP）。

2. **Claim 仍是唯一互斥**  
   - `UPDATE … WHERE status='queued' → dispatching`。  
   - 队列里若因 kick/replay/duplicate 出现重复 `event_id`：第二份 BRPOP 后 claim 失败 → **立即结束任务、释放槽**，不重试 claim（与今日「claim 失败则跳过」一致，仅改为不阻塞其它槽）。

3. **重试耗尽 → `failed`，释放槽**  
   - 不把失败事件自动再入队（避免毒丸打满并发）。  
   - 人工/门户 **replay** 须先把状态置回 `queued` 再 `LPUSH`（已有约定），重新进入排队。

4. **短暂 sleep 不释放槽**  
   - 当前重试间隔极短（毫秒级），占槽可接受。  
   - **本期不改**为「延迟队列 / 指数退避分钟级」；若将来退避变长，应改为：终态前写 `queued`+延迟入队并释放槽，另开设计，避免长 sleep 占满 `MAX`。

5. **与差旅 reclaim 的关系**  
   - `dispatching` 超时 reclaim（默认 900s）打回 `queued` 并可能 kick：  
     - 若原 task **仍在跑**（慢 Agent）：claim 已被占用逻辑上应以「加载时发现非预期状态 / 终态写库冲突」为准——实现时 **终态写入须带条件**（仅当仍为 `dispatching` 才更新），避免 reclaim 后二次消费与迟到写互相覆盖。  
   - 本期最小补强：`_persist_dispatch` 终态改为 `UPDATE … WHERE id=? AND status='dispatching'`（或等价），`rowcount=0` 则打日志放弃，**仍释放槽**。

6. **槽位与重试的容量直觉**  
   - 最坏：`MAX` 条都在做长 Agent + 内部重试 → 队列只进不出直到有槽空出。  
   - 这是刻意的背压，优于无上限打爆 LLM。运维用 `MAX` 与 Agent 超时治理，而不是靠无限加槽。

### 4.3 明确不做的重试模式（本期）

- 失败后自动无限 re-queue  
- 多 task 并行对同一 `event_id` 做 attempt  
- 用「加并发」代替「修 reclaim / kick」

## 5. 生命周期与停止

- `start_event_dispatch_worker`：起 **一个** dispatcher 协程（可改名 `dispatch_worker_loop` 实现弹性逻辑）。  
- `stop`：设 stop flag → 停止再取件 → `await` 在飞任务（有总超时，超时则 cancel）→ 退出。  
- 在飞 cancel：尽量保持与今日杀进程相同的最终一致性（依赖 reclaim）；文档注明强制 cancel 可能留下 `dispatching`，靠 reclaim 自愈。

## 6. 配置一览

| Env | 默认 | 含义 |
|-----|------|------|
| `EVENT_DISPATCH_WORKER` | `1` | 总开关（现有） |
| `EVENT_DISPATCH_DYNAMIC` | `1` | 是否按积压调 `target` |
| `EVENT_DISPATCH_CONCURRENCY_MAX` | `4` | 进程内最大并行事件数 |
| `EVENT_DISPATCH_SCALE_STEP` | `2` | 每 N 条积压目标 +1 |
| `EVENT_DISPATCH_IDLE_DOWNGRADE_SEC` | `30` | 空闲后逐步降 target |
| `MAX_DISPATCH_ATTEMPTS` | `5`（代码常量） | 单事件内 Agent 重试（异常 + error 状态） |

写入 `env.example` / `docker/env.example`。

## 7. 观测

日志（info/debug）：

- `target` / `in_flight` / `queue_len` 变化（降噪：仅变更时打）  
- claim 失败跳过、终态 CAS 失败（reclaim 竞态）

可选（本期可不做指标卡）：队列长度、在飞数暴露到 health/诊断。

## 8. 测试计划

无基础设施 / 可 mock Redis+DB：

1. `MAX=1`：串行，与旧行为一致（可用 barrier 测无重叠）。  
2. 积压抬升：`LLEN` mock 增大 → `target` 升至上限；多 task 可并行 `process`。  
3. 降码：队列空 + idle → `target` 逐步降，在飞不杀。  
4. **重试占槽**：mock `run_event_agent` 前两次抛错、第三次成功 → 整段期间 `in_flight` 不下降；不额外 `LPUSH`。  
5. **重复 event_id**：二次 claim 失败 → 快速释放槽，不影响其它在飞。  
6. **终态 CAS**：status 已非 `dispatching` 时 persist 不覆盖，任务仍正常结束。  
7. `DYNAMIC=0` + `MAX=2`：固定 2 并行，不看积压。

## 9. 风险与回滚

- 风险：`MAX` 过大打满 LLM/DB → 默认保守、文档强调。  
- 风险：与 reclaim 竞态 → 终态条件更新。  
- 回滚：`EVENT_DISPATCH_CONCURRENCY_MAX=1` 或关 worker 与现网运维手段一致。

## 10. 验收

1. 连续入队多条慢任务时，在飞数可升到 `MAX`，队列长度下降快于串行基线。  
2. 单条失败重试 3 次仍只占一槽，不复制出并行双跑。  
3. `MAX=1` 回归与改前一致。
