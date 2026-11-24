# 应用开放与接口安全机制 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地飞书式「App 开放包」：每 `app_id` 具备能力勾选、单把 App 凭证、IP 白名单、停用；机器调用强制四元校验；不合规开通路径可收口。

**Architecture:** 目录表扩展 + 能力订阅/凭证哈希落库；`app_open_security` 服务做校验；Portal 应用中心管理 API 配置；对已映射能力包的路由在依赖层挂 `require_app_capability`；浏览器会话调能力只验能力包+停用，App Key 调用额外验 IP。

**Tech Stack:** FastAPI + SQLAlchemy 2 异步；既有 `AuthService.resolve_client_ip` / API Key 哈希工具；Vue 3 管理详情页；pytest（`no_infrastructure` 优先）；MySQL `db-prod/` + PG `db-prod-pg/` 双迁移。

**Spec:** [`../specs/2026-11-24-app-open-api-security-design.md`](../specs/2026-11-24-app-open-api-security-design.md)

## Global Constraints

- Python ≤ 3.11；前端不引入 React。
- **空 IP 白名单 = 拒绝一切 App Key 机器调用**；可显式配置 `127.0.0.1` / `::1`。
- 能力粒度为**能力包**，禁止管理台按 HTTP path 勾选。
- M1 每 App **一把** Key/Secret；明文仅创建/轮换响应返回一次，库内只存哈希。
- 开发分支：`dev-agentscope-mcp2.x`；交付补测试并登记 `tests/CHECKLIST.md`。
- **平台总则**：新增对外/对 App 开通必须挂本机制；本计划 M1 先打通应用中心路径 + 六包映射 + 收口清单模板，不全量改写历史 Portal。
- 只新增迁移 SQL，不直接改生产库。

## File map

| 文件 | 职责 |
| --- | --- |
| `db-prod/V237-app-open-api-security.sql` | MySQL：能力 JSON、凭证哈希、IP 列表列（或旁表） |
| `db-prod-pg/V137-app-open-api-security.sql` | PG 同构 |
| `app/models/app_catalog.py` | ORM 字段 |
| `app/services/app_center/capability_packs.py` | 六包定义 + pack→路由操作映射 |
| `app/services/app_center/open_security.py` | 签发/轮换/校验（凭证、IP、能力、停用） |
| `app/services/app_center/catalog_store.py` / `catalog.py` | 读写开放安全字段 |
| `app/core/dependencies.py` 或 `app/core/app_open_access.py` | `require_app_capability` 依赖 |
| `app/api/portal/endpoints/app_center.py` | admin 开放安全 CRUD；既有 gate/invoke 挂校验 |
| `frontend/src/api/appCenter.ts` | 类型与 API |
| `frontend/src/views/AppCenterAdminDetail.vue` | 「开放与安全」区块 |
| `docs/superpowers/specs/...-inventory-closure.md`（可选短表） | 存量收口清单模板 |
| `tests/services/app_center/test_open_security.py` | 核心单测 |
| `tests/api/portal/test_app_open_security.py` | API |
| `tests/frontend/test_app_open_security_contract.py` | 管理 UI 契约 |
| `tests/CHECKLIST.md` | 交付登记 |

---

### Task 1: 能力包常量表 + 校验纯函数（先红）

**Files:**
- Create: `app/services/app_center/capability_packs.py`
- Create: `tests/services/app_center/test_capability_packs.py`

**Interfaces:**
- Produces: `CAPABILITY_PACKS: dict[str, CapabilityPack]`；`pack_codes()`；`resolve_pack_for_operation(operation: str) -> str | None`；M1 六包 code 与 spec §4.3 一致

- [ ] **Step 1: 写失败单测**

```python
# tests/services/app_center/test_capability_packs.py
import pytest
from app.services.app_center.capability_packs import (
    M1_PACK_CODES,
    resolve_pack_for_operation,
)

pytestmark = pytest.mark.no_infrastructure


def test_m1_pack_codes_match_spec():
    assert M1_PACK_CODES == (
        "app.catalog.read",
        "app.gate",
        "app.invoke",
        "app.external_ticket",
        "event.publish",
        "notify.test",
    )


def test_gate_operation_maps_to_pack():
    assert resolve_pack_for_operation("app_center.gate") == "app.gate"
```

- [ ] **Step 2: 跑测确认红**

Run: `.venv/bin/python -m pytest tests/services/app_center/test_capability_packs.py -q`  
Expected: FAIL（模块不存在）

- [ ] **Step 3: 最小实现 `capability_packs.py`**

定义 `CapabilityPack(code, title, operations: frozenset[str])`；`M1_PACK_CODES`；`resolve_pack_for_operation` 反查。

- [ ] **Step 4: 跑测绿**

Run: 同上 → PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/app_center/capability_packs.py tests/services/app_center/test_capability_packs.py
git commit -m "$(cat <<'EOF'
feat(app-center): add M1 capability pack catalog

EOF
)"
```

---

### Task 2: 开放安全纯逻辑（凭证哈希占位、IP、空名单）

**Files:**
- Create: `app/services/app_center/open_security.py`
- Create: `tests/services/app_center/test_open_security.py`

**Interfaces:**
- Consumes: `capability_packs.resolve_pack_for_operation`
- Produces:
  - `normalize_ip_allowlist(raw: list[str]) -> list[str]`
  - `ip_allowed(client_ip: str, allowlist: list[str]) -> bool`
  - `assert_machine_call_allowed(*, runtime_enabled, secret_hash_ok, allowlist, enabled_packs, operation, client_ip) -> None` 失败抛 `AppOpenSecurityError(code, message, http_status)`
  - `assert_session_capability_allowed(*, runtime_enabled, enabled_packs, operation) -> None`（**不**验 IP）
  - 空 `allowlist` → `code="ip_allowlist_empty"` 或 `ip_denied`

- [ ] **Step 1: 写失败单测（至少覆盖）**

```python
def test_empty_allowlist_rejects_machine_call():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=True,
            secret_hash_ok=True,
            allowlist=[],
            enabled_packs={"app.gate"},
            operation="app_center.gate",
            client_ip="1.2.3.4",
        )
    assert ei.value.code in {"ip_allowlist_empty", "ip_denied"}


def test_localhost_explicitly_allowed():
    assert_machine_call_allowed(
        runtime_enabled=True,
        secret_hash_ok=True,
        allowlist=["127.0.0.1"],
        enabled_packs={"app.gate"},
        operation="app_center.gate",
        client_ip="127.0.0.1",
    )


def test_session_path_skips_ip():
    assert_session_capability_allowed(
        runtime_enabled=True,
        enabled_packs={"app.gate"},
        operation="app_center.gate",
    )


def test_pack_not_enabled_denied():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_session_capability_allowed(
            runtime_enabled=True,
            enabled_packs=set(),
            operation="app_center.gate",
        )
    assert ei.value.code == "capability_denied"
```

- [ ] **Step 2: 跑红 → 实现 → 跑绿**

Run: `.venv/bin/python -m pytest tests/services/app_center/test_open_security.py -q`

- [ ] **Step 3: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(app-center): open-security gate for packs and IP allowlist

EOF
)"
```

---

### Task 3: 库表迁移 + ORM

**Files:**
- Create: `db-prod/V237-app-open-api-security.sql`
- Create: `db-prod-pg/V137-app-open-api-security.sql`
- Modify: `app/models/app_catalog.py`
- Modify: `app/services/app_center/catalog_store.py`（读写新列）
- Test: `tests/services/app_center/test_open_security_store_contract.py`（`no_infrastructure`：断言迁移文件存在且含列名）

**Interfaces:**
- Produces 列（挂 `ai_app_catalog`，幂等 `ADD COLUMN IF NOT EXISTS` / MySQL 等价）：
  - `open_capability_packs_json` TEXT/JSONB NULL — 已开通包 code 列表，默认 `[]`
  - `app_secret_hash` VARCHAR(128) NULL
  - `app_secret_prefix` VARCHAR(16) NULL — 展示用前缀
  - `app_ip_allowlist_json` TEXT/JSONB NULL — IP/CIDR 列表，默认 `[]`
  - 复用已有 `api_key_enabled`、`runtime_enabled`

- [ ] **Step 1: 契约测迁移文件**

```python
def test_migrations_declare_open_security_columns():
    root = Path(__file__).resolve().parents[3]
    for rel in (
        "db-prod/V237-app-open-api-security.sql",
        "db-prod-pg/V137-app-open-api-security.sql",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert "open_capability_packs" in text
        assert "app_secret_hash" in text
        assert "app_ip_allowlist" in text
```

- [ ] **Step 2: 写双库 SQL + ORM + store 映射**

- [ ] **Step 3: 跑契约绿；本地可用则 `./db-prod-pg/apply-sql.sh` 导入 V137（需确认 YES）**

- [ ] **Step 4: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(app-center): persist open capability packs, secret hash, IP allowlist

EOF
)"
```

---

### Task 4: 凭证签发 / 轮换服务

**Files:**
- Modify: `app/services/app_center/open_security.py`
- Modify: `app/services/app_center/catalog_store.py`
- Test: `tests/services/app_center/test_open_security.py`（扩展）

**Interfaces:**
- Produces: `async def issue_app_secret(app_id) -> str`（明文一次）；`async def rotate_app_secret(app_id) -> str`；`verify_app_secret(plain, hash) -> bool`
- 哈希：复用平台 `get_api_key_manager().hash_api_key`（或同等）；前缀取明文前 8 字符入库展示
- 轮换后旧哈希立即不可用

- [ ] **Step 1: 单测 issue/rotate/verify（可用内存假 store）**

- [ ] **Step 2: 实现 → 绿**

- [ ] **Step 3: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(app-center): issue and rotate per-app open secrets

EOF
)"
```

---

### Task 5: Admin API「开放与安全」

**Files:**
- Modify: `app/api/portal/endpoints/app_center.py`
- Modify: `frontend/src/api/appCenter.ts`（可与 Task 6 同 PR，本任务先完成后端测）
- Test: `tests/api/portal/test_app_open_security.py`

**Interfaces:**
- `GET /api/portal/app-center/admin/apps/{app_id}/open-security` → packs、prefix、allowlist、`has_secret`、`runtime_enabled`、`security_complete`（机器侧：有 secret ∧ allowlist 非空 ∧ 至少一包）
- `PUT .../open-security` body: `{ capability_packs: string[], ip_allowlist: string[] }` — **不**接收明文 secret
- `POST .../open-security/secret/rotate` → `{ app_secret: "<once>" }`
- 均 `require_admin`；写操作打 catalog audit（action=`open_security`）

- [ ] **Step 1: API 测（TestClient + 覆盖 admin）**  
  覆盖：空 allowlist 时 `security_complete=false`；rotate 返回一次明文；非 admin 403

- [ ] **Step 2: 实现端点 → 绿**

Run: `.venv/bin/python -m pytest tests/api/portal/test_app_open_security.py -q`

- [ ] **Step 3: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(app-center): admin APIs for open-security configuration

EOF
)"
```

---

### Task 6: 管理详情页 UI

**Files:**
- Modify: `frontend/src/views/AppCenterAdminDetail.vue`
- Modify: `frontend/src/api/appCenter.ts`
- Test: `tests/frontend/test_app_open_security_contract.py`

**Interfaces:**
- UI 区块标题「开放与安全」：六包勾选、IP 列表编辑、轮换密钥按钮、完成态提示（空 IP = 未完成机器开放）、复用运行启停

- [ ] **Step 1: 契约断言文案与 API 方法名**

```python
def test_admin_detail_has_open_security_section():
    text = (ROOT / "frontend/src/views/AppCenterAdminDetail.vue").read_text(encoding="utf-8")
    assert "开放与安全" in text
    assert "open-security" in text or "openSecurity" in text
    assert "ip_allowlist" in text or "ipAllowlist" in text
```

- [ ] **Step 2: 实现 UI（对齐现有 Detail 密度，勿营销页）**

- [ ] **Step 3: 契约 + `cd frontend && npx vue-tsc --noEmit`**

Run:  
`.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_app_open_security_contract.py -q`

- [ ] **Step 4: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(app-center): open-security settings UI on admin detail

EOF
)"
```

---

### Task 7: 网关挂载 — session 能力包 + App Key 机器路径

**Files:**
- Create: `app/core/app_open_access.py`（依赖工厂）
- Modify: `app/api/portal/endpoints/app_center.py`（`gate` / `invoke` / `external-ticket` / 目录读）
- Modify: `app/core/dependencies.py`（如需导出）
- 事件投递：在现有 event ingress 入口按 `event.publish` 挂载（若 M1 时间紧，可先只挂 app_center 四包，event/notify 留 TODO 与映射表仍保留）
- Test: 扩展 `tests/api/portal/test_app_open_security.py` + `tests/services/app_center/test_open_security.py`

**Interfaces:**
- Header 约定机器调用：`X-App-Id: {app_id}` + `X-App-Secret: {secret}`（或 `Authorization: AppSecret {app_id}:{secret}`，计划实现时二选一写死并测）
- Session 调用（`portal_session`）：解析 `app_id`（path 参数）→ `assert_session_capability_allowed`
- 机器调用：验 secret → IP（`AuthService.resolve_client_ip`）→ packs → runtime
- **兼容：** M1 对「尚未配置任何 open packs 且无 app_secret」的存量 App，session 路径可暂保留旧 gate 行为，但一旦管理员保存过开放配置（`open_security_configured=true` 或 packs/secret 非空），则强制新规则——避免一上线掐死现有 expense 等。行为写进测试。

- [ ] **Step 1: 单测「未配置开放安全 → 旧行为；已配置 → 强制能力包」**

- [ ] **Step 2: 实现依赖并挂到 gate/invoke/ticket**

- [ ] **Step 3: 跑相关 pytest 绿**

- [ ] **Step 4: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(app-center): enforce open-security on gated app-center APIs

EOF
)"
```

---

### Task 8: 存量收口清单模板 + CHECKLIST + spec 状态

**Files:**
- Create: `docs/superpowers/specs/2026-11-24-app-open-api-security-closure-checklist.md`（表格：路径、现状、迁入包、关闭/例外、负责人）
- Modify: `docs/superpowers/specs/2026-11-24-app-open-api-security-design.md` 状态 → 实现中
- Modify: `tests/CHECKLIST.md` 表头下新增一行

**Interfaces:**
- Produces: 收口模板至少含示例行（如「仅用户 API Key 调 V1 全能」→ 迁入或关闭）

- [ ] **Step 1: 写收口模板（3～5 行示例即可，不要求本 PR 关完）**

- [ ] **Step 2: CHECKLIST 登记验证命令**

```bash
.venv/bin/python -m pytest tests/services/app_center/test_capability_packs.py tests/services/app_center/test_open_security.py tests/api/portal/test_app_open_security.py -q
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_app_open_security_contract.py -q
cd frontend && npx vue-tsc --noEmit
```

- [ ] **Step 3: Commit**

```bash
git commit -m "$(cat <<'EOF'
docs(app-center): open-security closure checklist and test registry

EOF
)"
```

---

## 执行方式建议

- 推荐：`subagent-driven-development` 按 Task 1→8 顺序，每任务审阅后再下一件。  
- 或：`executing-plans` 同一会话连续做完。  
- **不要**跳过 Task 1–2 的纯逻辑测试直接写 UI。

## 风险与注意

- 信任代理：`resolve_client_ip` 已有 X-Forwarded-For 信任边界，文档提醒生产须正确配反代。  
- Secret 日志：禁止 info 打明文。  
- `notify.test` 若无后端试投 API：映射保留，调用返回明确「未接线」缺口码，勿假成功。
