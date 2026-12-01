# 事件对接自检 + 可运行脚本导出 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 管理员在来源详情一键验通签名/IP/路由/查结局；对接方导出 bash（可选 Python）脚本改密钥即可跑通同一路径。

**Architecture:** 后端 `integration_probe` 服务编排（持密钥 HMAC → `ingest_webhook` → IP 策略 → `build_event_outcome`）；Portal 暴露 `POST .../integration-probe`。前端新增脚本生成工具 + 来源详情按钮；对接 Markdown 顶部收敛为三步摘要。

**Tech Stack:** FastAPI + SQLAlchemy async；Vue 3 + TypeScript；pytest（`no_infrastructure` / portal API）；前端契约 `pytest --confcutdir=tests/frontend`。

## Global Constraints

- Python 3.11 only（禁止 3.12+ 语法）。
- 探针 `external_id` 必须以 `nanzi-probe-` 开头；不新建表。
- 自检 **不等** Agent `done`；查结局 HTTP/鉴权通且能解析 outcome 即 outcome 步成功。
- 导出脚本默认密钥占位 `<SOURCE_SECRET>`，禁止默认写入明文。
- 交付须更新 `tests/CHECKLIST.md`；功能改动补自动化测试。
- 文案遵守体验八条：失败说人话，不甩堆栈/权限码原文堆给用户。

---

## File Map

| 路径 | 职责 |
| --- | --- |
| `app/services/events/integration_probe.py` | 探针编排与步骤结果 |
| `app/schemas/event_ingress.py` | Probe 请求/响应 schema |
| `app/api/portal/endpoints/event_ingress.py` | `POST .../integration-probe` |
| `tests/services/events/test_integration_probe.py` | 服务单测 |
| `tests/api/portal/test_event_integration_probe.py` | Portal API 测（可 mock 服务） |
| `frontend/src/utils/eventIntegrationScripts.ts` | bash/Python 脚本生成 |
| `frontend/src/utils/eventIntegrationGuide.ts` | 顶部三步摘要 |
| `frontend/src/views/EventSourceDetail.vue` | 一键验通 UI + 脚本导出 |
| `frontend/src/components/events/EventCenterOpsHelpDrawer.vue` | 帮助里复制/下载脚本（如入口已有对接说明） |
| `tests/frontend/test_event_integration_scripts_contract.py` | 脚本/手册契约 |
| `tests/CHECKLIST.md` | 交付登记 |

---

### Task 1: `integration_probe` 服务 + 单测

**Files:**
- Create: `app/services/events/integration_probe.py`
- Create: `tests/services/events/test_integration_probe.py`
- Modify: `app/schemas/event_ingress.py`（Probe 模型）

**Interfaces:**
- Produces:
  - `PROBE_EXTERNAL_ID_PREFIX = "nanzi-probe-"`
  - `async def run_integration_probe(session, source: EventSource, *, client_ip: str, body: dict | None) -> IntegrationProbeResult`
  - `IntegrationProbeResult`：`ok: bool`, `event_id: str | None`, `probe_external_id: str | None`, `steps: list[ProbeStep]`；`ProbeStep`：`id`, `ok`, `title`, `detail`, `skipped: bool = False`

- [ ] **Step 1: 写会红的单测**（文件级 `pytestmark = pytest.mark.no_infrastructure`）

覆盖至少：
1. 无 `mapping_spec` → prerequisites 失败，后续 skipped。
2. IP 拒绝 → `ip_policy` 失败，后续 skipped。
3. mock `ingest_webhook` 返回有 `event_id` + `routed`，mock outcome → 全绿；`external_id` 以 `nanzi-probe-` 开头。
4. ingest 成功但 `routed=[]` → routing `ok=False`，总 `ok=False`。

- [ ] **Step 2: 跑测确认失败**

```bash
.venv/bin/python -m pytest tests/services/events/test_integration_probe.py -q
```

Expected: FAIL（模块/符号不存在）

- [ ] **Step 3: 实现 `integration_probe.py` + schema**

逻辑要点：
1. prerequisites：`secret_ref` 非空且 `mapping_spec` 存在（已发布映射）；否则失败。
2. `assert_ip_allowed(client_ip, source.ip_policy_json)`；捕获 `IpPolicyError` → ip 步失败并 skip 后续。
3. 构造 body：调用方传入或 `source.sample_body`（字段名以模型为准，无则 `{"id": probe_external_id, "message": "nanzi integration probe"}`）；保证映射用的 id 字段为 `nanzi-probe-<uuid>`（若未知映射路径，至少在常见 `id`/`external_id` 键写入前缀值）。
4. `get_secret` + `hmac.new(..., hashlib.sha256).hexdigest()`，按 `verify_prefix` 拼头；`body_bytes = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()`（与 dry-run 一致）。
5. `await ingest_webhook(session, source.source_key, body_bytes, headers, client_ip=client_ip)`。
6. routing 步看 `result.routed`。
7. outcome：加载 `InboundEvent`，`build_event_outcome`；`ok=True` 当事件属于该 source；detail 含 `state=...`。

- [ ] **Step 4: 跑测通过**

```bash
.venv/bin/python -m pytest tests/services/events/test_integration_probe.py -q
```

Expected: passed

- [ ] **Step 5: Commit**

```bash
git add app/services/events/integration_probe.py app/schemas/event_ingress.py tests/services/events/test_integration_probe.py
git commit -m "$(cat <<'EOF'
feat(events): 对接自检探针服务

管理员一键验通的编排核心：IP、HMAC 入站、路由、查结局分步结果。
EOF
)"
```

---

### Task 2: Portal API `integration-probe`

**Files:**
- Modify: `app/api/portal/endpoints/event_ingress.py`
- Create: `tests/api/portal/test_event_integration_probe.py`

**Interfaces:**
- Consumes: `run_integration_probe`
- Produces: `POST /api/portal/event-sources/{source_id}/integration-probe` → `{"data": IntegrationProbeOut}`

- [ ] **Step 1: 写 API 测**（mock `run_integration_probe` 或复用 portal 测试夹具）

断言：admin 可调；响应含 `steps`/`ok`；404 对未知 source。

- [ ] **Step 2: 跑测确认失败 → 实现 endpoint → 跑绿**

```bash
.venv/bin/python -m pytest tests/api/portal/test_event_integration_probe.py -q
```

- [ ] **Step 3: Commit**

```bash
git add app/api/portal/endpoints/event_ingress.py app/schemas/event_ingress.py tests/api/portal/test_event_integration_probe.py
git commit -m "feat(events): Portal 对接自检 API"
```

---

### Task 3: 前端脚本生成 + 手册三步摘要 + 契约测

**Files:**
- Create: `frontend/src/utils/eventIntegrationScripts.ts`
- Modify: `frontend/src/utils/eventIntegrationGuide.ts`
- Create: `tests/frontend/test_event_integration_scripts_contract.py`

**Interfaces:**
- Produces:
  - `buildIntegrationBashScript(opts: { origin, sourceKey, verifyHeader, verifyPrefix, sampleBodyJson?: string }): string`
  - `buildIntegrationPythonScript(opts): string`（可与 bash 同等行为）
  - guide 顶部含「下载对接脚本」三步

- [ ] **Step 1: 契约测（读源码断言）**

断言 bash 含：`openssl dgst`、`Authorization: Bearer`、`/api/v1/events/in/`、轮询或 `done`、占位 `<SOURCE_SECRET>`、不含假明文密钥样例如 `sk_live`。

- [ ] **Step 2: 实现 scripts + 改 guide 顶部 → 契约绿**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_event_integration_scripts_contract.py -q
```

- [ ] **Step 3: Commit**

```bash
git add frontend/src/utils/eventIntegrationScripts.ts frontend/src/utils/eventIntegrationGuide.ts tests/frontend/test_event_integration_scripts_contract.py
git commit -m "feat(events): 导出对接 bash/Python 脚本并收敛手册三步"
```

---

### Task 4: 来源详情 UI（一键验通 + 复制/下载脚本）

**Files:**
- Modify: `frontend/src/views/EventSourceDetail.vue`
- Modify: `frontend/src/api/` 下事件来源 API 模块（若有独立 client；否则视图内请求）
- Modify: `frontend/src/components/events/EventCenterOpsHelpDrawer.vue`（帮助内增加脚本按钮，若对接说明 tab 已存在）
- Create/Modify: `tests/frontend/test_event_integration_probe_ui_contract.py`（断言按钮文案「一键验通」、调用 path `integration-probe`）

- [ ] **Step 1: UI 契约红 → 接线绿**

行为：
- 「一键验通」→ POST probe → 步骤列表展示 ok/失败 detail。
- 「复制脚本」「下载 `.sh`」→ `buildIntegrationBashScript`。
- 文案注明：门户自检 IP ≠ 对方出口 IP，对方须跑脚本验证。

- [ ] **Step 2: `cd frontend && npx vue-tsc --noEmit`**

- [ ] **Step 3: Commit**

```bash
git commit -m "feat(events): 来源详情一键验通与脚本导出入口"
```

---

### Task 5: CHECKLIST + 定向回归 +（可选）实机点验

**Files:**
- Modify: `tests/CHECKLIST.md`

- [ ] **Step 1: 登记 CHECKLIST 一行**（中文标题 + 英文短名、文件、验证命令与 passed 数、未跑全量）

- [ ] **Step 2: 跑定向**

```bash
.venv/bin/python -m pytest tests/services/events/test_integration_probe.py tests/api/portal/test_event_integration_probe.py -q
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_event_integration_scripts_contract.py tests/frontend/test_event_integration_probe_ui_contract.py -q
```

- [ ] **Step 3: 本地 8002 实机点一次「一键验通」（允许稳定 uvicorn）**

- [ ] **Step 4: Commit CHECKLIST**

---

## Spec coverage check

| Spec 项 | Task |
| --- | --- |
| Portal 一键验通 API + 步骤 | 1–2, 4 |
| 不等 Agent done | 1 |
| `nanzi-probe-` 前缀 | 1 |
| bash/Python 脚本导出 | 3–4 |
| 手册三步摘要 | 3 |
| 密钥默认占位 | 3 |
| CHECKLIST + 测试 | 1–5 |
| 非目标：webhook/鉴权合并 | 不实现 |
