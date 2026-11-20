# 入站事件结局查询 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对齐 agent-autoloop：派发后把 Agent `summary` 挂回事件；来源用 Bearer 密钥 `GET /api/v1/events/{event}` 查结局；门户事件详情可读同一份结局。

**Architecture:** Worker 在 `chat_completion` 成功/失败后把 `summary`/`finished_at`/`error`/`attempts` 写入 `InboundEvent.dispatch`。新增纯函数 `build_event_outcome` 把事件映射为 autoloop `eventOutcome` 形状。公开 `GET /api/v1/events/{event_id}` 用 Bearer=来源密钥鉴权（非本源 / 无此号统一 404）。门户沿用现有 inbound 详情 API，只改前端展示；来源详情补充查结局 URL 文案。

**Tech Stack:** FastAPI + SQLAlchemy async；既有 `get_secret` / `plaintext:`；Vue 3 事件中心页；pytest。

**规格：** `docs/superpowers/specs/2026-11-19-event-outcome-query-design.md`  
**对照：** `.tmp/agent-autoloop/kernel/query.ts#eventOutcome`、`protocol/schema.json#eventOutcome`、`tests/event-outcome.test.ts`

## Global Constraints

- 不做主动 HTTP 回调对方系统。
- 响应形状对齐 `eventOutcome` required 字段：`event` / `routed` / `paused` / `runs[]`。
- `paused` P0 恒 `[]`；`runs[].events` 终态填 `[]`（无 receipt emits）。
- 别的来源密钥查本源事件 → 404（与「没有」不可区分）；无/错 Bearer → 401。
- `event` / `run` 用 Mozi UUID/字符串 id（不改成整数）。
- 运行时查结局路径不调 LLM。
- 测试：pytest；不代跑 `./dev.sh`。

---

## 文件结构

| 文件 | 责任 |
| --- | --- |
| Modify `app/services/events/dispatch_worker.py` | 成功写 `dispatch.summary` / `finished_at`；失败保留 `error` |
| Create `app/services/events/event_outcome.py` | `build_event_outcome` + Bearer 解析来源 |
| Modify `app/schemas/event_ingress.py` | `IngestResult.event` 别名；`EventOutcome` / `EventOutcomeRun` 模型 |
| Modify `app/api/v1/endpoints/event_ingest.py` | `GET /{event_id}` 结局查询 |
| Modify `app/api/v1/api.py` | 若路由拆分需要则挂载（优先仍挂在 `/events`） |
| Modify `tests/services/events/test_dispatch_worker.py` | 断言 summary 落库 |
| Create `tests/services/events/test_event_outcome.py` | 映射 + 鉴权语义单测 |
| Create `tests/api/v1/test_event_outcome_http.py`（或既有 api 测目录惯例） | HTTP 401/404/200 |
| Modify `frontend/src/views/InboundEvents.vue` | 详情展示结局字段 |
| Modify `frontend/src/views/EventSourceDetail.vue` | 联调：查结局 URL + Bearer 说明 |
| Modify `frontend/src/api/eventIngress.ts` | `buildOutcomeUrl` |

---

### Task 1: Worker 把 summary 挂回 dispatch

**Files:**
- Modify: `app/services/events/dispatch_worker.py`（成功/失败 `_persist_dispatch` 附近）
- Test: `tests/services/events/test_dispatch_worker.py`

**Interfaces:**
- Consumes: `run_event_agent` → `dict` 含 `content` / `trace_id` / `conversation_id`
- Produces: `dispatch` JSON 额外字段：
  - `summary: str`（成功；截断至 2000 字符）
  - `finished_at: str`（ISO-8601 UTC，成功或最终失败）
  - 既有 `error` / `attempts` / `run_id` / `conversation_id` 不变

- [ ] **Step 1: 写失败测——成功派发必须带 summary**

在 `test_dispatch_worker.py` 的 `test_direct_keeps_target_agent_id_never_sys_agent_chat` 末尾追加断言（或新测 `test_dispatch_persists_summary_and_finished_at`）：

```python
@pytest.mark.asyncio
async def test_dispatch_persists_summary_and_finished_at(monkeypatch):
    event = _event(route_hits=["route-direct"])
    route = _route(id="route-direct", target_agent_id="agent-x")

    async def fake_run(agent_id, prompt, *, dispatch_mode, user_info=None):
        return {
            "agent_id": agent_id,
            "trace_id": "tr-9",
            "conversation_id": "c-9",
            "content": "整理完了",
        }

    # …同现有测：monkeypatch run_event_agent / AsyncSessionLocal / _load_* / _persist_dispatch
    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    assert event.dispatch["summary"] == "整理完了"
    assert event.dispatch.get("finished_at")
    assert event.dispatch["run_id"] == "tr-9"
```

- [ ] **Step 2: 跑测确认失败**

Run: `cd nanzi-ai-agent-platform && .venv/bin/pytest tests/services/events/test_dispatch_worker.py::test_dispatch_persists_summary_and_finished_at -v`  
Expected: FAIL（`summary` KeyError 或 assert）

- [ ] **Step 3: 实现最小改动**

在 `dispatch_worker.py` 顶部附近加：

```python
_SUMMARY_MAX = 2000

def _truncate_summary(text: Optional[str]) -> str:
    raw = (text or "").strip()
    if len(raw) <= _SUMMARY_MAX:
        return raw
    return raw[:_SUMMARY_MAX]
```

成功分支写 dispatch 时：

```python
from datetime import datetime, timezone

finished_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
dispatch = {
    "dispatch_mode": dispatch_mode,
    "target_agent_id": target_agent_id,
    "route_id": route_id_snap,
    "attempts": attempts,
    "conversation_id": run_result.get("conversation_id"),
    "trace_id": run_result.get("trace_id"),
    "run_id": run_result.get("trace_id") or run_result.get("run_id"),
    "agent_name": run_result.get("agent_name"),
    "summary": _truncate_summary(run_result.get("content")),
    "finished_at": finished_at,
}
```

失败终态分支同样写 `finished_at`（保留 `error`）。

- [ ] **Step 4: 跑测通过**

Run: `.venv/bin/pytest tests/services/events/test_dispatch_worker.py -v`  
Expected: PASS（含新测与原有测）

- [ ] **Step 5: Commit**

```bash
git add app/services/events/dispatch_worker.py tests/services/events/test_dispatch_worker.py
git commit -m "$(cat <<'EOF'
feat(events): persist agent summary on inbound event dispatch

EOF
)"
```

---

### Task 2: `build_event_outcome` 纯函数（对齐 eventOutcome）

**Files:**
- Create: `app/services/events/event_outcome.py`
- Create: `tests/services/events/test_event_outcome.py`

**Interfaces:**
- Consumes: `InboundEvent`（`id`/`source_key`/`status`/`route_hits`/`dispatch`）
- Produces:

```python
def build_event_outcome(event: InboundEvent) -> dict[str, Any]:
    """Return autoloop-shaped eventOutcome dict (JSON-ready)."""
```

状态映射：
- `queued` / `received` / `routed` → run `state="queued"`（若已有 route；无 route 则 `runs=[]`）
- `dispatched` → `state="done"`，`summary` 取 `dispatch.summary`
- `failed` → `state="cancelled"`，`error` 取 `dispatch.error`
- `unmatched` → `routed=[]`，`runs=[]`
- `paused` 恒 `[]`
- `routed`：优先 `route_hits` 字符串列表；否则 `[]`
- 有 route 但尚无 `dispatch.run_id`：仍给一条 run，`run` 可用 `""` 或占位 `"pending"`——**定稿用** `dispatch.get("run_id") or event.id` 仅当已有 dispatch；queued 且无 dispatch 时 `run` 填 `"pending"`

- [ ] **Step 1: 写失败测**

```python
# tests/services/events/test_event_outcome.py
from types import SimpleNamespace
from app.services.events.event_outcome import build_event_outcome

def _ev(**kwargs):
    defaults = dict(
        id="evt-1",
        source_key="shop",
        status="queued",
        route_hits=["route-a"],
        dispatch=None,
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)

def test_queued_outcome_shape():
    out = build_event_outcome(_ev())
    assert out["event"] == "evt-1"
    assert out["routed"] == ["route-a"]
    assert out["paused"] == []
    assert out["runs"][0]["state"] == "queued"
    assert out["runs"][0]["summary"] is None
    assert out["runs"][0]["error"] is None
    assert out["runs"][0]["finishedAt"] is None
    assert out["runs"][0]["events"] is None

def test_done_includes_summary():
    out = build_event_outcome(
        _ev(
            status="dispatched",
            dispatch={
                "route_id": "route-a",
                "run_id": "tr-1",
                "summary": "整理完了",
                "finished_at": "2026-11-19T04:00:00Z",
                "attempts": 1,
            },
        )
    )
    run = out["runs"][0]
    assert run["state"] == "done"
    assert run["summary"] == "整理完了"
    assert run["finishedAt"] == "2026-11-19T04:00:00Z"
    assert run["events"] == []
    assert run["error"] is None
    assert run["attempts"] == 1
    assert run["rule"] == "route-a"
    assert run["run"] == "tr-1"

def test_failed_maps_to_cancelled():
    out = build_event_outcome(
        _ev(
            status="failed",
            dispatch={"route_id": "r1", "run_id": "t", "error": "网络断了", "attempts": 3, "finished_at": "2026-11-19T05:00:00Z"},
        )
    )
    run = out["runs"][0]
    assert run["state"] == "cancelled"
    assert run["error"] == "网络断了"
    assert run["summary"] is None
```

- [ ] **Step 2: 跑测确认失败**

Run: `.venv/bin/pytest tests/services/events/test_event_outcome.py -v`  
Expected: FAIL import / not found

- [ ] **Step 3: 实现 `event_outcome.py`**

```python
# app/services/events/event_outcome.py
from __future__ import annotations
from typing import Any, Optional

def build_event_outcome(event: Any) -> dict[str, Any]:
    route_hits = list(event.route_hits or [])
    dispatch = event.dispatch if isinstance(getattr(event, "dispatch", None), dict) else {}
    status = str(getattr(event, "status", "") or "")

    if status == "unmatched" or (status in {"received"} and not route_hits):
        return {"event": event.id, "routed": [], "paused": [], "runs": []}

    routed = [str(x) for x in route_hits]
    rule = str(dispatch.get("route_id") or (routed[0] if routed else ""))
    attempts = int(dispatch.get("attempts") or 0)
    run_id = dispatch.get("run_id") or dispatch.get("trace_id") or "pending"
    finished_at = dispatch.get("finished_at")
    error = dispatch.get("error")

    if status == "dispatched":
        state, summary, err, events = "done", dispatch.get("summary"), None, []
    elif status == "failed":
        state, summary, err, events = "cancelled", None, error, []
    else:
        state, summary, err, events = "queued", None, (error if attempts else None), None

    return {
        "event": event.id,
        "routed": routed,
        "paused": [],
        "runs": [
            {
                "run": run_id,
                "rule": rule,
                "state": state,
                "attempts": attempts,
                "error": err,
                "finishedAt": finished_at,
                "summary": summary,
                "events": events,
            }
        ],
    }
```

（可按测微调；保持字段名 camelCase `finishedAt` 与参考一致。）

- [ ] **Step 4: 跑测通过**

Run: `.venv/bin/pytest tests/services/events/test_event_outcome.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/events/event_outcome.py tests/services/events/test_event_outcome.py
git commit -m "$(cat <<'EOF'
feat(events): map inbound events to autoloop eventOutcome shape

EOF
)"
```

---

### Task 3: Bearer 鉴权 + `GET /api/v1/events/{event_id}`

**Files:**
- Modify: `app/services/events/event_outcome.py`（加 `resolve_source_by_bearer`）
- Modify: `app/schemas/event_ingress.py`（`EventOutcomeOut` 等）
- Modify: `app/api/v1/endpoints/event_ingest.py`
- Create: `tests/services/events/test_event_outcome_auth.py` 与/或 API 测

**Interfaces:**
- Consumes: `Authorization: Bearer <secret>`；`get_secret`；`EventSource` / `InboundEvent`
- Produces: HTTP 200 `eventOutcome` JSON；401 无/错密钥；404 非本源或无事件

鉴权约定（P0，与现网 `plaintext:` 一致）：

```python
async def find_source_for_bearer(session, token: str) -> Optional[EventSource]:
    """Match Bearer token to EventSource.secret_ref via plaintext: equality first."""
    if not token:
        return None
    ref = f"plaintext:{token}"
    row = (
        await session.execute(select(EventSource).where(EventSource.secret_ref == ref))
    ).scalar_one_or_none()
    return row
```

（若后续 secret 进凭据中心，再扩展扫描 `get_secret`；P0 测只用 `plaintext:`。）

- [ ] **Step 1: 写失败测（服务层鉴权语义）**

```python
@pytest.mark.asyncio
async def test_outcome_wrong_source_is_none():
    # 构造 shop 事件；ops 来源密钥 → lookup 返回 None（调用方映射 404）
    ...
```

HTTP 级（FastAPI TestClient / AsyncClient，跟仓库既有 api 测风格）：

```python
def test_get_event_outcome_requires_bearer(client):
    r = client.get("/api/v1/events/evt-missing")
    assert r.status_code == 401

def test_get_event_outcome_other_source_404(client, seeded_shop_event, ops_bearer):
    r = client.get(f"/api/v1/events/{seeded_shop_event}", headers={"Authorization": f"Bearer {ops_bearer}"})
    assert r.status_code == 404

def test_get_event_outcome_ok(client, seeded_shop_event, shop_bearer):
    r = client.get(f"/api/v1/events/{seeded_shop_event}", headers={"Authorization": f"Bearer {shop_bearer}"})
    assert r.status_code == 200
    body = r.json()
    assert body["event"] == seeded_shop_event
    assert "runs" in body and "paused" in body and "routed" in body
```

种子数据：内存/测试库插入 `EventSource(secret_ref="plaintext:s3cret", source_key="shop")` + `InboundEvent`。

- [ ] **Step 2: 跑测确认失败**

Run: `.venv/bin/pytest tests/services/events/test_event_outcome_auth.py tests/api -k event_outcome -v`  
Expected: FAIL（路由 404 / 未实现）

- [ ] **Step 3: 实现路由**

在 `event_ingest.py` 增加（注意路径：`/events` 前缀已在 `api.py`；ingest 是 `/in/{source_key}`，结局是 `/{event_id}`）：

```python
from fastapi import Header
from app.services.events.event_outcome import build_event_outcome, find_source_for_bearer

def _bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None

@router.get("/{event_id}", summary="来源查询入站事件结局")
async def get_event_outcome(
    event_id: str,
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    token = _bearer_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="unauthorized")
    source = await find_source_for_bearer(db, token)
    if source is None:
        raise HTTPException(status_code=401, detail="unauthorized")
    event = (
        await db.execute(select(InboundEvent).where(InboundEvent.id == event_id))
    ).scalar_one_or_none()
    if event is None or event.source_key != source.source_key:
        raise HTTPException(status_code=404, detail="没有这条事件")
    return build_event_outcome(event)
```

**路由顺序：** 把 `GET /{event_id}` 注册在不会吞掉 `/in/...` 的位置（`/in/{source_key}` 已是更具体前缀，FastAPI 可并存）。

Schema 可选：`response_model` 用宽松 `dict` 或显式 Pydantic（字段名 `finishedAt` 需 `alias` / `serialization_alias`）。

- [ ] **Step 4: 跑测通过**

Run: `.venv/bin/pytest tests/services/events/test_event_outcome.py tests/services/events/test_event_outcome_auth.py -v` 以及仓库里新建的 HTTP 测  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/events/event_outcome.py app/api/v1/endpoints/event_ingest.py app/schemas/event_ingress.py tests/
git commit -m "$(cat <<'EOF'
feat(events): add Bearer GET /api/v1/events/{id} outcome query

EOF
)"
```

---

### Task 4: 入站应答增加 `event` 别名（兼容 `event_id`）

**Files:**
- Modify: `app/schemas/event_ingress.py`（`IngestResult`）
- Modify: 既有 ingest 测（若有断言字段名）

**Interfaces:**
- Produces: JSON 同时含 `event` 与 `event_id`（同值）；`duplicate` / `routed` 不变；可保留 `queued`/`ignored`

- [ ] **Step 1: 写/改测**

```python
def test_ingest_result_includes_event_alias():
    r = IngestResult(event_id="e1", duplicate=False, routed=["r1"], queued=True)
    data = r.model_dump(mode="json")
    # 或 model_dump(by_alias=True) 视实现而定
    assert data.get("event") == "e1" or data.get("event_id") == "e1"
```

推荐实现：

```python
class IngestResult(BaseModel):
    event_id: Optional[str] = None
    duplicate: bool = False
    routed: List[str] = Field(default_factory=list)
    queued: bool = False
    ignored: bool = False

    @computed_field  # pydantic v2
    @property
    def event(self) -> Optional[str]:
        return self.event_id
```

- [ ] **Step 2–4: 红→绿→Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(events): expose ingest response event alias for autoloop parity

EOF
)"
```

---

### Task 5: 门户「入站事件」详情展示结局

**Files:**
- Modify: `frontend/src/views/InboundEvents.vue`

**Interfaces:**
- Consumes: `detail.dispatch.summary` / `error` / `finished_at` / `run_id` / `attempts`；`detail.status`
- Produces: 详情抽屉中「派发结局」区块（人话字段，不只 JSON）

- [ ] **Step 1: 在详情里加结局区（保留原 dispatch JSON 可折叠或置下）**

在「摘要」（进站 mapped summary）之后增加：

```vue
<div v-if="detail.dispatch" class="rounded-md border border-gray-200 bg-gray-50 p-3">
  <div class="mb-2 text-sm font-medium text-gray-800">派发结局</div>
  <div class="grid grid-cols-2 gap-2 text-sm">
    <div><span class="text-gray-500">状态</span><div>{{ detail.status }}</div></div>
    <div><span class="text-gray-500">run</span><div class="break-all font-mono text-xs">{{ detail.dispatch.run_id || '—' }}</div></div>
    <div class="col-span-2"><span class="text-gray-500">summary</span><div class="whitespace-pre-wrap">{{ detail.dispatch.summary || '—' }}</div></div>
    <div class="col-span-2" v-if="detail.dispatch.error"><span class="text-gray-500">error</span><div class="text-red-700">{{ detail.dispatch.error }}</div></div>
    <div><span class="text-gray-500">attempts</span><div>{{ detail.dispatch.attempts ?? '—' }}</div></div>
    <div><span class="text-gray-500">finished_at</span><div>{{ detail.dispatch.finished_at || '—' }}</div></div>
  </div>
</div>
```

列表行可选：失败时 title 悬停显示 `dispatch.error`（非必须）。

- [ ] **Step 2: 手动点开** `http://127.0.0.1:8002/dashboard/inbound-events` 看已有 dispatched 事件（若尚无 summary，等 Task1 后再派一条）

- [ ] **Step 3: Commit**

```bash
git add frontend/src/views/InboundEvents.vue
git commit -m "$(cat <<'EOF'
feat(events): show dispatch outcome fields in inbound event detail

EOF
)"
```

---

### Task 6: 来源详情联调说明（查结局 URL）

**Files:**
- Modify: `frontend/src/api/eventIngress.ts`
- Modify: `frontend/src/views/EventSourceDetail.vue`

**Interfaces:**
- Produces:

```ts
export function buildOutcomePath(eventId: string): string {
  return `/api/v1/events/${encodeURIComponent(eventId)}`
}
export function buildOutcomeUrl(eventId: string, origin = window.location.origin): string {
  return `${origin}${buildOutcomePath(eventId)}`
}
```

- [ ] **Step 1: 在 ingest URL 卡片旁/下增加「查结局」说明**

文案要点（短）：

- 入站成功应答里的 `event`（或 `event_id`）即平台事件编号  
- 查询：`GET /api/v1/events/{event}`，头：`Authorization: Bearer <来源密钥>`（与轮换密钥同一把）  
- 示例占位：`GET ${origin}/api/v1/events/<event_id>`  
- 不做主动回调

可复制模板按钮：复制 `curl -s -H "Authorization: Bearer <密钥>" "${origin}/api/v1/events/<event_id>"`。

- [ ] **Step 2: 浏览器打开来源详情确认文案可见**

- [ ] **Step 3: Commit**

```bash
git add frontend/src/api/eventIngress.ts frontend/src/views/EventSourceDetail.vue
git commit -m "$(cat <<'EOF'
feat(events): document Bearer outcome query on source detail

EOF
)"
```

---

## Spec 覆盖自检

| Spec 项 | Task |
| --- | --- |
| summary / finished_at 挂回事件 | Task 1 |
| eventOutcome 形状 | Task 2 |
| Bearer GET + 401/404 口径 | Task 3 |
| ingest `event` 别名 | Task 4 |
| 门户详情可读结局 | Task 5 |
| 来源详情联调说明 | Task 6 |
| 不做主动回调 | 全局约束 / 无对应实现任务 |

---

## 执行交接

Plan complete and saved to `docs/superpowers/plans/2026-11-19-event-outcome-query.md`.

**两种执行方式：**

1. **Subagent-Driven（推荐）** — 每任务新开子代理，任务间复查  
2. **Inline Execution** — 本会话按 `executing-plans` 连续做，设检查点  

选哪个？
