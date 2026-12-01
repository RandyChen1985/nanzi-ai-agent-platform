# 查结局访问记录 + 来源 IP 策略 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为事件来源增加有序 IP 策略（入站+查结局共用），并为鉴权成功后的查结局请求落访问日志，供入站详情展示。

**Architecture:** 纯逻辑模块 `ip_policy.py` 负责通配匹配与先匹配先生效；规则 JSON 挂在 `ai_event_sources.ip_policy_json`。入站在验签前校验 IP；查结局在 Bearer 命中后来源后校验 IP，再查事件，并按口径同步写入 `ai_event_outcome_query_logs`（401 不写）。门户扩展来源 PATCH 与 outcome-queries 分页；前端来源详情第四 Tab + 入站详情时间线。

**Tech Stack:** Python 3.11 / FastAPI / SQLAlchemy 2 / Pydantic 2 / Vue 3 + TS；迁移 `db-prod/V243-…` 与 `db-prod-pg/V143-…`；pytest（`no_infrastructure` 纯逻辑；HTTP/门户连库用例须 scoped teardown）。

**Spec:** `docs/superpowers/specs/2026-12-01-event-outcome-query-access-log-design.md`

## Global Constraints

- 空策略 / null / `[]` = 一律拒绝；`0.0.0.0` + `allow` = 放行全部 IPv4
- 规则自上而下先匹配先生效；扫完无命中 = 默认拒绝
- pattern：单 IPv4、`a.b.*.*` 整段通配、`0.0.0.0`；action：`allow` | `deny`
- 查结局日志：记 200 / 403(IP) / 404；**不记 401**；写库失败不阻断响应
- 入站 IP 拒只返回 403，不写查结局表
- 文案用「查结局」「IP 策略」；不对普通人展示内部码原文
- 既有来源：迁移 **backfill** `[{"pattern":"0.0.0.0","action":"allow"}]`，避免上线即打断现网；**新建**来源默认 `null`/`[]`（须配置）
- Python 3.11 语法；MySQL / PG 迁移不混用；交付更新 `tests/CHECKLIST.md`
- 连真实库禁止无 WHERE 的 delete / 裸 TRUNCATE

## File map

| 文件 | 职责 |
| --- | --- |
| `app/services/events/ip_policy.py` | normalize / match / assert；`IpPolicyError` |
| `app/services/events/outcome_query_log.py` | 写日志 + 30 天清理 |
| `app/models/event_ingress.py` | `ip_policy_json`；新模型 `EventOutcomeQueryLog` |
| `db-prod/V243-event-ip-policy-and-outcome-query-logs.sql` | MySQL |
| `db-prod-pg/V143-event-ip-policy-and-outcome-query-logs.sql` | PG |
| `app/schemas/event_ingress.py` | `IpPolicyRule`、来源字段、日志 DTO、`outcome_query_count` |
| `app/services/events/ingest_service.py` | ingest 接受 `client_ip`，验签前 assert |
| `app/api/v1/endpoints/event_ingest.py` | 解析 IP；查结局写日志 + 403 |
| `app/api/portal/endpoints/event_ingress.py` | PATCH `ip_policy`；outcome-queries |
| `app/services/ai/scheduler_service.py` | 维护任务里 prune 查结局日志 |
| `frontend/src/api/eventIngress.ts` | 类型与 API |
| `frontend/src/views/EventSourceDetail.vue` | 第四 Tab |
| `frontend/src/views/EventSources.vue`（及入站详情抽屉） | 查结局记录 UI |
| 帮助组件 / `eventIntegrationGuide` | 一句 IP 说明 |
| `tests/services/events/test_ip_policy.py` 等 | 单测与契约 |

---

### Task 1: IP 策略纯逻辑（TDD）

**Files:**
- Create: `app/services/events/ip_policy.py`
- Test: `tests/services/events/test_ip_policy.py`

**Interfaces:**
- Produces:
  - `class IpPolicyError(Exception): code: str; message: str; matched_rule: str | None = None`
  - `def normalize_ip_policy(raw: list | None) -> list[dict]:` → `[{"pattern": str, "action": "allow"|"deny"}, ...]`；非法抛 `ValueError`
  - `def evaluate_ip_policy(client_ip: str, policy: list | None) -> tuple[bool, str | None]:` → `(allowed, matched_rule_summary)`；`matched_rule` 形如 `allow:10.10.*.*` / `deny:1.2.3.4` / `default_deny` / `unconfigured`
  - `def assert_ip_allowed(client_ip: str, policy: list | None) -> str:` 通过返回 `matched_rule`；否则抛 `IpPolicyError(code="ip_denied", ...)`

- [ ] **Step 1: 写失败用例**

```python
# tests/services/events/test_ip_policy.py
import pytest

pytestmark = pytest.mark.no_infrastructure


def test_unconfigured_denies():
    from app.services.events.ip_policy import evaluate_ip_policy

    ok, rule = evaluate_ip_policy("1.2.3.4", None)
    assert ok is False and rule == "unconfigured"
    ok2, rule2 = evaluate_ip_policy("1.2.3.4", [])
    assert ok2 is False and rule2 == "unconfigured"


def test_allow_all_zero():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [{"pattern": "0.0.0.0", "action": "allow"}]
    ok, rule = evaluate_ip_policy("203.0.113.9", policy)
    assert ok is True and rule == "allow:0.0.0.0"


def test_wildcard_and_order():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [
        {"pattern": "10.10.1.1", "action": "deny"},
        {"pattern": "10.10.*.*", "action": "allow"},
    ]
    ok, rule = evaluate_ip_policy("10.10.1.1", policy)
    assert ok is False and rule == "deny:10.10.1.1"
    ok2, _ = evaluate_ip_policy("10.10.2.3", policy)
    assert ok2 is True


def test_default_deny_when_no_match():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [{"pattern": "10.0.0.1", "action": "allow"}]
    ok, rule = evaluate_ip_policy("10.0.0.2", policy)
    assert ok is False and rule == "default_deny"


def test_normalize_rejects_bad_pattern():
    from app.services.events.ip_policy import normalize_ip_policy

    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "10.*.1.1", "action": "allow"}])  # 非整段 * 非法
    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "1.2.3.4", "action": "block"}])
```

- [ ] **Step 2: 跑测确认失败**

Run: `.venv/bin/python -m pytest tests/services/events/test_ip_policy.py -q`  
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `ip_policy.py`**

要点：
- `0.0.0.0` 仅作「任意 IPv4」哨兵（不要当成字面 0.0.0.0 主机）
- 通配：四段，每段为十进制 `0-255` 或 `*`；禁止 `10.*.1.1` 这类中间夹数字段混用以外的混乱——**允许任意段为 `*`**，但每段只能是完整 `*` 或完整数字（禁止 `1*`）
- `normalize_ip_policy`：去空白、校验 action、去重保留首次顺序
- 无效 `client_ip` → 视为不匹配任何 allow（最终 default_deny / unconfigured）

- [ ] **Step 4: 跑测通过**

Run: `.venv/bin/python -m pytest tests/services/events/test_ip_policy.py -q`  
Expected: PASS

- [ ] **Step 5: Commit**（仅当用户要求提交时执行）

```bash
git add app/services/events/ip_policy.py tests/services/events/test_ip_policy.py
git commit -m "$(cat <<'EOF'
feat(events): add ordered IP policy matcher for event sources

EOF
)"
```

---

### Task 2: 迁移 + ORM

**Files:**
- Create: `db-prod/V243-event-ip-policy-and-outcome-query-logs.sql`
- Create: `db-prod-pg/V143-event-ip-policy-and-outcome-query-logs.sql`
- Modify: `app/models/event_ingress.py`
- Test: `tests/models/test_event_ingress_models.py`（扩展断言列/表存在于模型）

**Interfaces:**
- Produces: `EventSource.ip_policy_json`；`class EventOutcomeQueryLog` → `__tablename__ = "ai_event_outcome_query_logs"`

- [ ] **Step 1: 写模型契约失败断言**

在 `tests/models/test_event_ingress_models.py` 增加（`no_infrastructure` 若已有则跟随）：

```python
def test_event_source_has_ip_policy_json():
    from app.models.event_ingress import EventSource
    assert hasattr(EventSource, "ip_policy_json")


def test_outcome_query_log_model():
    from app.models.event_ingress import EventOutcomeQueryLog
    assert EventOutcomeQueryLog.__tablename__ == "ai_event_outcome_query_logs"
```

- [ ] **Step 2: 跑测确认失败**

Run: `.venv/bin/python -m pytest tests/models/test_event_ingress_models.py -q -k "ip_policy or outcome_query"`  
Expected: FAIL

- [ ] **Step 3: MySQL 迁移**

```sql
-- db-prod/V243-event-ip-policy-and-outcome-query-logs.sql
ALTER TABLE `ai_event_sources`
  ADD COLUMN `ip_policy_json` JSON NULL
  COMMENT '有序 IP 策略 [{pattern,action}]；空/NULL=未配置拒绝'
  AFTER `owner_user_id`;

UPDATE `ai_event_sources`
SET `ip_policy_json` = JSON_ARRAY(JSON_OBJECT('pattern', '0.0.0.0', 'action', 'allow'))
WHERE `ip_policy_json` IS NULL;

CREATE TABLE IF NOT EXISTS `ai_event_outcome_query_logs` (
  `id` CHAR(36) NOT NULL,
  `event_id` VARCHAR(36) NULL,
  `source_key` VARCHAR(64) NULL,
  `http_status` INT NOT NULL,
  `deny_reason` VARCHAR(32) NULL,
  `matched_rule` VARCHAR(128) NULL,
  `event_status` VARCHAR(32) NULL,
  `client_ip` VARCHAR(64) NULL,
  `user_agent` VARCHAR(512) NULL,
  `created_at` DATETIME NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_outcome_query_event_created` (`event_id`, `created_at`),
  KEY `idx_outcome_query_source_created` (`source_key`, `created_at`),
  KEY `idx_outcome_query_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

- [ ] **Step 4: PG 迁移**（等价：`JSONB`；backfill 用 `jsonb_build_array(jsonb_build_object(...))`）

- [ ] **Step 5: 更新 ORM**

`EventSource` 增加：

```python
ip_policy_json = Column(JSON, nullable=True)
```

新建：

```python
class EventOutcomeQueryLog(Base):
    __tablename__ = "ai_event_outcome_query_logs"
    id = Column(String(36), primary_key=True)
    event_id = Column(String(36), nullable=True)
    source_key = Column(String(64), nullable=True)
    http_status = Column(Integer, nullable=False)
    deny_reason = Column(String(32), nullable=True)
    matched_rule = Column(String(128), nullable=True)
    event_status = Column(String(32), nullable=True)
    client_ip = Column(String(64), nullable=True)
    user_agent = Column(String(512), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        Index("idx_outcome_query_event_created", "event_id", "created_at"),
        Index("idx_outcome_query_source_created", "source_key", "created_at"),
        Index("idx_outcome_query_created", "created_at"),
    )
```

- [ ] **Step 6: 跑模型测**

Run: `.venv/bin/python -m pytest tests/models/test_event_ingress_models.py -q`  
Expected: PASS（迁移导入由本地/CI 另做；本任务不改生产库）

- [ ] **Step 7: Commit**（用户要求时）

---

### Task 3: Schema + 门户读写 `ip_policy`

**Files:**
- Modify: `app/schemas/event_ingress.py`
- Modify: `app/api/portal/endpoints/event_ingress.py`（`_source_out` / `update_event_source` / create 默认）
- Test: `tests/schemas/test_event_ingress_schema.py`；`tests/api/portal/test_event_ingress_portal.py`

**Interfaces:**
- Produces:
  - `class IpPolicyRule(BaseModel): pattern: str; action: Literal["allow","deny"]`
  - `EventSourceOut.ip_policy: list[IpPolicyRule] | None`（从 `ip_policy_json` 映射）
  - `EventSourceUpdate.ip_policy: list[IpPolicyRule] | None`
  - PATCH 时 `normalize_ip_policy`；非法 → 400

- [ ] **Step 1: Schema 单测（失败先写）**

```python
def test_event_source_update_accepts_ip_policy():
    from app.schemas.event_ingress import EventSourceUpdate
    u = EventSourceUpdate(ip_policy=[{"pattern": "10.10.*.*", "action": "allow"}])
    assert u.ip_policy[0].pattern == "10.10.*.*"
```

- [ ] **Step 2: 实现 schema + `_source_out` 映射 `ip_policy=row.ip_policy_json`**

`update_event_source`：

```python
if "ip_policy" in data:
    from app.services.events.ip_policy import normalize_ip_policy
    try:
        data["ip_policy_json"] = normalize_ip_policy(data.pop("ip_policy"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
```

创建来源：不自动写入 allow-all；保持 `ip_policy_json=None`。

- [ ] **Step 3: 门户测** — PATCH 合法规则 200；非法 pattern 400；GET 回显列表

Run: `.venv/bin/python -m pytest tests/schemas/test_event_ingress_schema.py tests/api/portal/test_event_ingress_portal.py -q`  
Expected: 相关用例 PASS（造数 teardown 只删本用例 source_key）

- [ ] **Step 4: Commit**（用户要求时）

---

### Task 4: 入站路径接入 IP

**Files:**
- Modify: `app/services/events/ingest_service.py` — `ingest_webhook(..., client_ip: str)`
- Modify: `app/api/v1/endpoints/event_ingest.py` — `AuthService.resolve_client_ip(request)` 传入；捕获 `IpPolicyError` → 403
- Test: `tests/api/v1/test_event_ingest.py`（扩展）；必要时 `tests/services/events/test_*.py` fixture 补 `ip_policy_json=[{"pattern":"0.0.0.0","action":"allow"}]`

**Interfaces:**
- Consumes: `assert_ip_allowed` / `IpPolicyError`
- 多来源无关；按 URL `source_key` 加载的那一行策略

- [ ] **Step 1: 写失败/期望用例**

- 来源策略空 → ingest 403，`detail` 含可读「未在允许范围内」或稳定 code 映射
- 策略 `0.0.0.0` allow → 现有验签成功路径仍通
- **回归**：所有创建 `EventSource(...)` 的 ingest/outcome 测试夹具补 allow-all，避免误红

- [ ] **Step 2: 实现**

在 `_load_enabled_source` 之后、`get_secret` 之前：

```python
from app.services.events.ip_policy import assert_ip_allowed, IpPolicyError
assert_ip_allowed(client_ip, source.ip_policy_json)
```

端点：

```python
from app.services.auth_service import AuthService
client_ip = AuthService.resolve_client_ip(request)
...
except IpPolicyError as exc:
    raise HTTPException(status_code=403, detail=exc.message) from None
```

- [ ] **Step 3: 跑测**

Run: `.venv/bin/python -m pytest tests/api/v1/test_event_ingest.py -q`  
Expected: PASS

- [ ] **Step 4: Commit**（用户要求时）

---

### Task 5: 查结局日志写入 + HTTP 接线

**Files:**
- Create: `app/services/events/outcome_query_log.py`
- Modify: `app/api/v1/endpoints/event_ingest.py` — `get_event_outcome` 接受 `Request`；顺序 Bearer → IP → 事件；写日志
- Test: `tests/services/events/test_outcome_query_log.py`；扩展 `tests/api/v1/test_event_outcome_http.py`

**Interfaces:**
- Produces:
  - `async def record_outcome_query(session, *, event_id, source_key, http_status, deny_reason=None, matched_rule=None, event_status=None, client_ip=None, user_agent=None) -> None:`  
    内部 try/except 打 warning，不抛给调用方；自行 `commit` 或与调用方约定由调用方 commit——**推荐：使用独立 short session 或 `session.add` + 调用方在 return 前 `commit`，失败 rollback 不影响已算好的响应**。实现选：**`record_outcome_query` 用 `AsyncSessionLocal()` 独立会话 commit**，与业务会话解耦，保证「写失败不阻断」。
- 多 Bearer 命中：IP **任一** matched source 放行即过；403 时 `source_key` 取第一个拒绝的来源；200/404 的 `source_key` 用事件上的或第一个允许的来源。

- [ ] **Step 1: 单测 record + HTTP 矩阵**

```python
@pytest.mark.asyncio
async def test_record_outcome_query_inserts_row():
    # insert then select by event_id; delete WHERE id=...
    ...

# HTTP:
# 401 → 表中无新行
# 空策略 + 合法 Bearer → 403 + 有行 deny_reason=ip_denied
# allow-all + 错 event → 404 + 有行
# allow-all + 本源 event → 200 + 有行
```

- [ ] **Step 2: 实现 `get_event_outcome` 伪码顺序**

```python
token = ...
if not token: raise 401  # no log
sources = await find_sources_for_bearer(...)
if not sources: raise 401  # no log
client_ip = AuthService.resolve_client_ip(request)
ua = (request.headers.get("user-agent") or "")[:512]

allowed_sources = []
last_deny = None
for s in sources:
    ok, rule = evaluate_ip_policy(client_ip, s.ip_policy_json)
    if ok:
        allowed_sources.append((s, rule))
    elif last_deny is None:
        last_deny = (s, rule)
if not allowed_sources:
    s, rule = last_deny
    await record_outcome_query(..., source_key=s.source_key, http_status=403,
        deny_reason="ip_denied", matched_rule=rule, event_id=event_id, client_ip=..., user_agent=ua)
    raise HTTPException(403, detail="来源 IP 未在允许范围内")

allowed_keys = {s.source_key for s, _ in allowed_sources}
event = ...
if event is None or event.source_key not in allowed_keys:
    sk = event.source_key if event is not None else allowed_sources[0][0].source_key
    await record_outcome_query(..., http_status=404, event_status=getattr(event,"status",None), ...)
    raise HTTPException(404, ...)
await record_outcome_query(..., http_status=200, event_status=event.status, source_key=event.source_key, ...)
return build_event_outcome(event)
```

OpenAPI responses 增加 403 说明。

- [ ] **Step 3: 跑测**

Run: `.venv/bin/python -m pytest tests/services/events/test_outcome_query_log.py tests/api/v1/test_event_outcome_http.py tests/services/events/test_event_outcome_auth.py -q`  
Expected: PASS

- [ ] **Step 4: Commit**（用户要求时）

---

### Task 6: 门户查结局查询 API

**Files:**
- Modify: `app/schemas/event_ingress.py` — `InboundEventOut.outcome_query_count: int = 0`；`OutcomeQueryLogOut`；list data
- Modify: `app/api/portal/endpoints/event_ingress.py`
- Test: `tests/api/portal/test_event_outcome_queries.py`（新建）

**Interfaces:**
- `GET /api/portal/inbound-events/{event_id}/outcome-queries?page&size`
- 详情附加 `outcome_query_count` / `outcome_query_last_at`
- 列表 items 带 `outcome_query_count`（子查询或二次聚合；注意性能，可用 `selectin` 批量 count）

- [ ] **Step 1: 失败契约测** — 路由存在、分页、字段名

- [ ] **Step 2: 实现**

```python
@router.get("/inbound-events/{event_id}/outcome-queries")
async def list_outcome_queries(...):
    await _get_event_or_404(...)
    # count + page from EventOutcomeQueryLog where event_id=... order by created_at desc
```

详情：查 count + max(created_at)。列表：对当前页 event ids 一次 `GROUP BY event_id` count。

- [ ] **Step 3: 跑测**

Run: `.venv/bin/python -m pytest tests/api/portal/test_event_outcome_queries.py -q`  
Expected: PASS

- [ ] **Step 4: Commit**（用户要求时）

---

### Task 7: 前端 IP 策略 Tab

**Files:**
- Modify: `frontend/src/api/eventIngress.ts`
- Modify: `frontend/src/views/EventSourceDetail.vue`
- Test: `tests/frontend/test_event_center_contract.py`（或新建 `test_event_ip_policy_contract.py`）

**Interfaces:**
- `DetailTab` 增加 `'ip_policy'`
- UI：有序列表、上下移、允许/拒绝、空态、放行全部、删光确认、保存走现有 update API

- [ ] **Step 1: 契约测**

```python
def test_detail_has_ip_policy_tab():
    text = _read(DETAIL)
    assert "ip_policy" in text
    assert "IP 策略" in text
    assert "未配置 IP" in text
    assert "0.0.0.0" in text
```

- [ ] **Step 2: 实现 Tab 与保存**（遵守体验八条：空态说清怎么办；不堆内部码）

- [ ] **Step 3: 跑测**

Run: `.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_event_center_contract.py -q`  
（若新建文件则带上该文件）  
Expected: PASS

可选：`cd frontend && npx vue-tsc --noEmit`

- [ ] **Step 4: Commit**（用户要求时）

---

### Task 8: 前端查结局记录 + 帮助文案

**Files:**
- Modify: `frontend/src/api/eventIngress.ts` — `listOutcomeQueries`；`InboundEvent.outcome_query_count`
- Modify: `frontend/src/views/EventSources.vue`（入站详情抽屉；若详情在独立组件则改对应文件）
- Modify: 帮助/对接说明组件（`EventCenterOpsHelpDrawer.vue` 或 guide 常量）
- Test: `tests/frontend/test_event_center_contract.py` / `test_event_center_integration_help_contract.py`

- [ ] **Step 1: 契约** — 断言「查结局记录」「对方还没有用密钥轮询」「已查结局」；帮助含 IP 策略一句

- [ ] **Step 2: 实现时间线表格 + 列表徽标**

- [ ] **Step 3: 跑前端契约**

Run: `.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_event_center_contract.py tests/frontend/test_event_center_integration_help_contract.py -q`  
Expected: PASS

- [ ] **Step 4: Commit**（用户要求时）

---

### Task 9: 30 天清理

**Files:**
- Modify: `app/services/events/outcome_query_log.py` — `async def prune_outcome_query_logs(session, retention_days: int = 30) -> int`
- Modify: `app/services/ai/scheduler_service.py` — 在现有 audit/maintenance job 中调用（与 MCP outbound prune 并列）
- Test: `tests/services/events/test_outcome_query_log_prune.py`

- [ ] **Step 1: 测** — 插入过期/未过期行，prune 后只剩未过期；`DELETE ... WHERE created_at < :cutoff`（带 WHERE）

- [ ] **Step 2: 实现并挂到 `_system_audit_log_partition_maintenance`（或同文件等价维护函数）try/except，失败 warning 不中断其它清理

- [ ] **Step 3: 跑测 PASS + Commit（用户要求时）

---

### Task 10: CHECKLIST、回归与实机

**Files:**
- Modify: `tests/CHECKLIST.md`（表头下新增一行）
- 回归跑相关套件；本地导入迁移后 `./dev.sh` 实机点 Tab / 查结局

- [ ] **Step 1: 定向回归**

```bash
.venv/bin/python -m pytest \
  tests/services/events/test_ip_policy.py \
  tests/services/events/test_outcome_query_log.py \
  tests/api/v1/test_event_ingest.py \
  tests/api/v1/test_event_outcome_http.py \
  tests/api/portal/test_event_outcome_queries.py \
  tests/api/portal/test_event_ingress_portal.py \
  tests/models/test_event_ingress_models.py \
  tests/schemas/test_event_ingress_schema.py -q
```

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend \
  tests/frontend/test_event_center_contract.py \
  tests/frontend/test_event_center_integration_help_contract.py -q
```

- [ ] **Step 2: 更新 CHECKLIST**（中文标题 + 英文短名、改动文件、命令与 passed 数、未跑全量原因、日期）

- [ ] **Step 3: 实机** — 确认迁移已导入；`./dev.sh`；来源详情 IP 策略 Tab；空策略 403；allow-all 后查结局详情出现记录

- [ ] **Step 4: Commit**（用户要求时）

---

## Spec coverage self-check

| Spec 项 | Task |
| --- | --- |
| IP 有序 allow/deny + 通配 + 0.0.0.0 + 空拒绝 + 默认拒绝 | 1, 2, 3 |
| 入站验签前 IP；403 不写查结局表 | 4 |
| 查结局 200/403/404 写日志；401 不写 | 5 |
| 门户 count / 分页 logs | 6 |
| 第四 Tab UI | 7 |
| 查结局记录 UI + 帮助 | 8 |
| 30 天清理 | 9 |
| 测试 + CHECKLIST + 验收 | 10 |
| 既有来源不打断 | 2 backfill |

无 TBD；命名与 Task 1–5 接口一致。
