# 入站事件结局查询（对齐 agent-autoloop）

| 项 | 内容 |
| --- | --- |
| 状态 | 设计稿（待实现） |
| 日期 | 2026-11-19 |
| 对照 | agent-autoloop `GET /v1/events/:id` → `eventOutcome`（`kernel/query.ts#eventOutcome`、`protocol/schema.json#eventOutcome`、`tests/event-outcome.test.ts`） |
| 原则 | **像素级对齐协议行为与响应形状**；不做「主动回调对方 URL」；适配器仍只翻译、不对外 HTTP |

---

## 1. 闭环（与参考一致）

```text
POST /api/v1/events/in/{source_key}  →  200 { event, duplicate, routed }
… Agent 异步跑完，结局挂回该事件 …
GET  /api/v1/events/{event}          →  200 eventOutcome
      Authorization: Bearer <来源密钥>
```

对方隔一段时间用**同一把来源密钥**查应答里的 `event` 编号；别的身份/别的来源一律当「没有这条事件」。

---

## 2. 响应形状（照搬 schema）

成功 `200`，字段与 `eventOutcome` 一致（`additionalProperties: false` 语义：不多塞字段）：

```json
{
  "event": "<平台事件 id>",
  "routed": ["<命中的路由展示名或 id>"],
  "paused": [],
  "runs": [
    {
      "run": "<run/trace id>",
      "rule": "<路由名或 id>",
      "state": "queued | claimed | unknown | done | nothing | cancelled",
      "attempts": 0,
      "error": null,
      "finishedAt": "2026-11-19T04:00:00.000Z",
      "summary": "回执一句话 / Agent 最终正文摘要",
      "events": null
    }
  ]
}
```

| 字段 | Mozi 映射（尽量贴参考） |
| --- | --- |
| `event` | `InboundEvent.id`（平台已是 UUID 字符串；参考为整数——**形状同名，类型沿用 Mozi id**） |
| `routed` | 命中路由的可读名列表；无则 `[]` |
| `paused` | P0 无暂停能力 → 恒 `[]`（字段保留，对齐 schema required） |
| `runs[].run` | `dispatch.run_id` / `trace_id`；尚未开跑可省略整段或占位（见状态表） |
| `runs[].rule` | 命中 `EventRoute` 的 id 或展示名 |
| `runs[].state` | 见下表 |
| `runs[].attempts` | `dispatch.attempts`，默认 0 |
| `runs[].error` | 失败原因；成功为 `null` |
| `runs[].finishedAt` | 终态时间 ISO；未结束为 `null` |
| `runs[].summary` | Agent 最终正文摘要；未结束或非本源独占时为 `null`（P0 单源单跑 → 做成后必有） |
| `runs[].events` | 参考里是回执 `emits` 的新事件；Mozi P0 **无回执发事件** → 终态填 `[]` 或未结束 `null`（与「无 emits」语义一致，不伪造） |

### 状态映射

| Mozi 现状 | `runs[].state` |
| --- | --- |
| 已入队未领 | `queued` |
| Worker 已取、Agent 未返回（若可观测） | `claimed` |
| 派发成功 | `done` |
| 派发失败（含重试用尽） | `cancelled`（连续失败不再试，对齐参考「没做成」终态）；重试等待中仍 `queued` + `attempts`/`error` |
| 无路由 | `runs: []`，顶层 `routed: []` |

P0 不做参考的 `nothing` / `unknown` 特判，除非现有 worker 已能区分。

---

## 3. 鉴权与 404 口径（照搬测试意图）

来自 `event-outcome.test.ts`：

1. **只有该来源的密钥**能读到自己发出的事件。
2. owner / 其它来源 / 无密钥 / 乱密钥 → **401**（无身份）或与「不存在」不可区分的 **404**（有身份但非本源 / 无此号）。
3. 别的来源的事件与「根本没有」对调用方表现一致（都是 404），避免枚举编号。
4. 非法 id → 404。

Mozi 落地：

- `GET /api/v1/events/{event_id}` 使用 **Bearer = 来源 HMAC 明文密钥**（与轮换时下发的同一把；存在凭据中心，经 `secret_ref` 取出比对）。
- 校验：密钥能解析到来源 `source_key`，且 `InboundEvent.source_key` 与之相同；否则 404。
- 门户侧已有 `GET /api/portal/.../inbound-events/{id}`（会话 RBAC）保留，不替代来源侧查询。

---

## 4. 派发侧必须补的一刀（否则查不到 summary）

参考在 `finish` 回执里写入 `summary`，查询原样吐出。Mozi 当前 `dispatch` 只有 `conversation_id` / `run_id`，**缺正文**。

Worker 在 `chat_completion` 成功后：

- 把最终 `content`（截断到合理上限，对齐参考 summary 量级即可）写入 `dispatch.summary`；
- 写入 `dispatch.finished_at`；
- `status=dispatched` 对外映射为 run `state=done`。

失败路径已有 `dispatch.error` / `attempts`，查询映射即可。

---

## 5. 入站应答字段对齐（小改）

参考 ingest：`{ "event": 34, "duplicate": false, "routed": ["…"] }`。

Mozi 现有若为 `event_id` / `queued` 等，**来源可见应答改为同时兼容**：

- 主字段：`event`（= 原 `event_id`）、`duplicate`、`routed`（字符串数组）
- 可暂时保留旧别名一版，避免已联调脚本立刻断；文档与页面示例以参考字段名为准。

---

## 6. 页面（顺手，不另起产品）

| 位置 | 做什么 |
| --- | --- |
| 来源详情 | 联调说明：`POST …/in/{key}` 与 `GET …/events/{event}` + Bearer；贴应答/查询示例（照 protocol 文案缩写） |
| 事件详情 | 展示与 `eventOutcome` 同构的结局：`state` / `summary` / `error` / `run` |

不配「结果回调 URL」。

---

## 7. 非目标

- 主动 HTTP 回调对方业务系统
- 完整移植 pause / replayRule / receipt `events` emits 链
- 改写 Agent 回执协议为 autoloop Result JSON（P0 只用 chat 正文当 `summary`）

---

## 8. 验收

1. 对签名入站 → 应答含 `event` + `routed`；用该来源密钥 `GET /api/v1/events/{event}` → `runs[0].state` 随派发从 `queued`→`done`，`summary` 非空。
2. 换另一来源密钥查同一 `event` → 404；无 Bearer → 401。
3. 门户事件详情能看到同一份 `summary`。
4. 单测对照 `event-outcome.test.ts` 的鉴权与终态字段（Mozi 版，不必起完整 hub）。
