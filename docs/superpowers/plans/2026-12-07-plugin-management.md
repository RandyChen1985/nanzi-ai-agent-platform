# 插件管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按 `docs/superpowers/specs/2026-12-07-plugin-management-design.md` 落地「智能体开发平台 → 插件管理」：配置启停、测连接、能力清单、业务调用流水（原文 + 认证密钥例外）。

**Architecture:** 注册表补元数据；`ai_plugin_settings` / `ai_plugin_call_logs` 存配置与流水；Portal `/api/portal/plugins*` 读写；`http_transport` 经 `sys_module` + `contextvars` 写日志；前端独立全页列表+详情三 Tab。

**Tech Stack:** FastAPI、SQLAlchemy 2 async、Fernet（`app.utils.encryption.APIKeyManager`）、Vue3+TS、pytest（`no_infrastructure` + Portal API）、MySQL `V261` / PG `V161`（若实现时版本已被占用则顺延）。

## Global Constraints

- 方案 B：多插件列表架子，本期只透 ecology10
- 日志业务原文不脱敏；仅 `app_secret` / `access_token` / `refresh_token` 落库前 `***`
- 探测只写 `last_probe_*`，不写 call_logs
- PUT 省略/空 `app_secret` = 保留原密文
- DB 已启用配置 > env 开发兜底
- 菜单码：`menu:plugin_management`；`element:plugin_management:view` / `:edit`
- 测试放 `tests/`；交付更新 `tests/CHECKLIST.md`
- Python 3.11；MySQL/PG 迁移成对；不改旧迁移

---

## File Structure

```text
db-prod/V261-plugin-management.sql
db-prod-pg/V161-plugin-management.sql
app/models/plugin_settings.py
app/plugins/runtime/registry.py          # 元数据 + list_plugins
app/plugins/runtime/metadata.py          # PluginMeta / Capability 类型（可选独立文件）
app/plugins/ecology10/plugin.py          # 注册带 display_name/capabilities
app/plugins/ecology10/http_transport.py  # 写日志
app/plugins/ecology10/call_log_context.py
app/plugins/ecology10/sys_modules.py     # 枚举常量
app/services/plugin_settings_service.py
app/services/plugin_call_log_service.py
app/api/portal/endpoints/plugins.py
app/api/portal/api.py                    # include_router
app/services/menu_seed.py
scripts/gen_menu_seed_sql.py             # INCREMENTAL 登记
app/services/permission_service.py       # 显示名
app/services/ai/scheduler_service.py     # 30 天清理挂钩
frontend/src/router/index.ts
frontend/src/views/PluginManagement.vue
frontend/src/api/plugins.ts              # 若项目惯用独立 api 模块
tests/plugins/test_registry_metadata.py
tests/plugins/test_http_transport_call_log.py
tests/services/test_plugin_settings_service.py
tests/api/portal/test_plugins.py
tests/frontend/test_plugin_management_contract.py
tests/CHECKLIST.md
```

---

### Task 1: 迁移 + ORM 模型

**Files:**
- Create: `db-prod/V261-plugin-management.sql`
- Create: `db-prod-pg/V161-plugin-management.sql`
- Create: `app/models/plugin_settings.py`
- Test: `tests/services/test_plugin_settings_service.py`（先写模型 import / 表名契约，服务测在 Task 3）

**Produces:**
- 表 `ai_plugin_settings`、`ai_plugin_call_logs`
- 类 `AIPluginSetting`、`AIPluginCallLog`

- [ ] **Step 1: 写 MySQL 迁移**

`db-prod/V261-plugin-management.sql`：

```sql
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS ai_plugin_settings (
  plugin_key VARCHAR(64) NOT NULL COMMENT '插件键，如 ecology10',
  enabled TINYINT(1) NOT NULL DEFAULT 0,
  base_url VARCHAR(512) NULL,
  app_key VARCHAR(256) NULL,
  corpid VARCHAR(128) NULL,
  app_secret_encrypted TEXT NULL,
  last_probe_at DATETIME NULL,
  last_probe_ok TINYINT(1) NULL,
  last_probe_message VARCHAR(512) NULL,
  updated_by VARCHAR(128) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (plugin_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='内置插件运行配置（全局一套）';

CREATE TABLE IF NOT EXISTS ai_plugin_call_logs (
  id BIGINT NOT NULL AUTO_INCREMENT,
  plugin_key VARCHAR(64) NOT NULL,
  sys_module VARCHAR(64) NOT NULL,
  request_body MEDIUMTEXT NULL,
  response_body MEDIUMTEXT NULL,
  operator_name VARCHAR(128) NOT NULL DEFAULT '系统',
  status VARCHAR(16) NOT NULL COMMENT 'success|error',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY ix_plugin_calls_key_created (plugin_key, created_at),
  KEY ix_plugin_calls_key_status_created (plugin_key, status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='插件业务调用流水';
```

- [ ] **Step 2: 写 PG 迁移**

`db-prod-pg/V161-plugin-management.sql`：同等结构（`BOOLEAN`、`BIGSERIAL`、`TEXT`、同名索引）。

- [ ] **Step 3: ORM**

```python
# app/models/plugin_settings.py
from datetime import datetime
from sqlalchemy import BigInteger, Boolean, Column, DateTime, String, Text
from app.core.orm import Base

class AIPluginSetting(Base):
    __tablename__ = "ai_plugin_settings"
    plugin_key = Column(String(64), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    base_url = Column(String(512), nullable=True)
    app_key = Column(String(256), nullable=True)
    corpid = Column(String(128), nullable=True)
    app_secret_encrypted = Column(Text, nullable=True)
    last_probe_at = Column(DateTime, nullable=True)
    last_probe_ok = Column(Boolean, nullable=True)
    last_probe_message = Column(String(512), nullable=True)
    updated_by = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class AIPluginCallLog(Base):
    __tablename__ = "ai_plugin_call_logs"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    plugin_key = Column(String(64), nullable=False)
    sys_module = Column(String(64), nullable=False)
    request_body = Column(Text, nullable=True)
    response_body = Column(Text, nullable=True)
    operator_name = Column(String(128), nullable=False, default="系统")
    status = Column(String(16), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
```

- [ ] **Step 4: 本地对开发库执行迁移（本机 PG 用 V161；若仅 MySQL 用 V261）并确认表存在**

- [ ] **Step 5: Commit**

```bash
git add db-prod/V261-plugin-management.sql db-prod-pg/V161-plugin-management.sql app/models/plugin_settings.py
git commit -m "feat(plugins): add plugin settings and call log tables"
```

---

### Task 2: 注册表元数据

**Files:**
- Modify: `app/plugins/runtime/registry.py`
- Modify: `app/plugins/ecology10/plugin.py`
- Test: `tests/plugins/test_registry_metadata.py`

**Produces:**
- `PluginCapability(module, name, method, path)`
- `PluginMeta(key, display_name, summary, capabilities)`
- `register_plugin(key, factory, meta=...)`
- `list_plugin_metas() -> list[PluginMeta]`

- [ ] **Step 1: 失败测试**

```python
# tests/plugins/test_registry_metadata.py
import pytest
pytestmark = pytest.mark.no_infrastructure

def test_list_plugin_metas_includes_ecology10_capabilities():
    from app.plugins.ecology10.plugin import ensure_registered
    from app.plugins.runtime.registry import list_plugin_metas
    ensure_registered()
    metas = {m.key: m for m in list_plugin_metas()}
    assert "ecology10" in metas
    assert metas["ecology10"].display_name
    paths = {c.path for c in metas["ecology10"].capabilities}
    assert "/oauth2/access_token" in paths
    assert "/api/workflow/core/paService/v1/submitRequest" in paths
```

- [ ] **Step 2: 跑测确认红**

Run: `.venv/bin/python -m pytest --confcutdir=tests/plugins tests/plugins/test_registry_metadata.py -q`  
Expected: FAIL（`list_plugin_metas` 不存在）

- [ ] **Step 3: 实现 registry + ecology10 meta**

`register_plugin` 增加可选 `meta`；`ecology10` 的 capabilities 对齐部署说明表（认证 3 + 流程 7 + 文件 1 + 部门 1 + 人员 3）。保持 `get_active_plugin` 行为不变。

- [ ] **Step 4: 跑测绿 + Commit**

```bash
git commit -m "feat(plugins): expose plugin registry metadata for management UI"
```

---

### Task 3: Settings / CallLog 服务

**Files:**
- Create: `app/services/plugin_settings_service.py`
- Create: `app/services/plugin_call_log_service.py`
- Create: `app/plugins/ecology10/sys_modules.py`
- Create: `app/plugins/ecology10/call_log_context.py`
- Test: `tests/services/test_plugin_settings_service.py`

**Produces:**
- `get_setting(db, key)` / `upsert_setting(db, key, *, enabled, base_url, app_key, corpid, app_secret, updated_by)`  
  - `app_secret` 为 `None` 或 `""` → 不改密文  
  - 加密用 `APIKeyManager().encrypt_api_key` / `decrypt_api_key`
- `resolve_runtime_config(db, key) -> RuntimeConfig | None`：已启用且必填齐才返回；否则 `None`（开发 env 兜底逻辑写在此，标明 source）
- `is_configured(row)` / `derive_status(row) -> 未配置|已停用|已启用` + `probe_failed` 标志
- `append_call_log(...)` / `list_call_logs(..., page, page_size, status, sys_module, since, until)` / `prune_call_logs(retention_days=30)`
- `set_operator_name(name)` / `get_operator_name() -> str`（contextvars，默认 `系统`）
- `redact_auth_payload(sys_module, body_dict_or_text) -> str`：对 auth 模块字段打 `***`；其它原样 JSON 序列化；硬顶 256 KiB + `…[truncated]`

- [ ] **Step 1: 写失败单测（无 DB：加密保留、截断、脱敏）**

```python
def test_empty_secret_keeps_previous_encrypted(monkeypatch):
    # mock session：先 upsert 有 secret，再 upsert secret=""，断言密文未变
    ...

def test_redact_access_token_request_hides_app_secret():
    from app.services.plugin_call_log_service import redact_auth_payload
    out = redact_auth_payload("auth.access_token", {"app_key": "k", "app_secret": "s"})
    assert "s" not in out and "***" in out

def test_truncate_body_at_256kib():
    from app.services.plugin_call_log_service import truncate_body
    raw = "x" * (256 * 1024 + 10)
    out = truncate_body(raw)
    assert out.endswith("…[truncated]")
    assert len(out) <= 256 * 1024 + 20
```

- [ ] **Step 2: 实现至绿**

- [ ] **Step 3: Commit**

```bash
git commit -m "feat(plugins): add settings and call-log services"
```

---

### Task 4: http_transport 埋点 + Service 传入 sys_module

**Files:**
- Modify: `app/plugins/ecology10/http_transport.py`
- Modify: `app/plugins/ecology10/service/*.py`、`reject.py`（凡调用 `request_json`/`request_bytes` 处）
- Test: `tests/plugins/test_http_transport_call_log.py`

**Produces:**
- `request_json(..., *, sys_module: str, plugin_key: str = "ecology10")`
- 成功：`status=success`，body 经 redact + truncate 后 `append_call_log`（可用可注入的 `log_sink` 便于单测；默认调 service）
- HTTP/解析失败：仍写 `status=error`，再 re-raise
- 写日志异常吞掉并 `logger.exception`
- `request_bytes`：`file.download` 的 response 记 `{"bytes": N}` 而非正文

- [ ] **Step 1: 失败测试（httpx MockTransport）**

```python
@pytest.mark.asyncio
async def test_request_json_logs_success(monkeypatch):
    captured = []
    async def sink(**kwargs):
        captured.append(kwargs)
    # monkeypatch transport 日志 sink
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True}))
    await request_json(method="POST", url="http://x/api", json_body={"a": 1},
                       sys_module="flow.submit", transport=transport, log_sink=sink)
    assert captured[0]["status"] == "success"
    assert captured[0]["sys_module"] == "flow.submit"

@pytest.mark.asyncio
async def test_request_json_logs_error_on_http_400():
    ...
```

- [ ] **Step 2: 改 transport 签名；各 Service 传入对应 `sys_modules` 常量**

映射示例：
- `AuthService.getAuthAccessToken` → `auth.access_token`
- `FlowService.submitRequestV1` → `flow.submit`
- `FileService.downloadFileV2` → `file.download`
- （完整列表见设计 6.2）

- [ ] **Step 3: 跑 `tests/plugins/` 相关（含既有 auth/flow 测，确保签名兼容）至绿**

- [ ] **Step 4: Commit**

```bash
git commit -m "feat(plugins): log ecology10 HTTP calls with module context"
```

---

### Task 5: Portal API + Probe

**Files:**
- Create: `app/api/portal/endpoints/plugins.py`
- Modify: `app/api/portal/api.py`（`include_router(plugins.router, prefix="/plugins", ...)`）
- Test: `tests/api/portal/test_plugins.py`

**Produces:**

| 方法 | 路径 | 权限 |
| :--- | :--- | :--- |
| GET | `/` | `element:plugin_management:view`（admin 旁路） |
| GET | `/{key}` | view |
| PUT | `/{key}` | edit |
| POST | `/{key}/probe` | edit |
| GET | `/{key}/calls` | view |

响应列表项含：`key, display_name, summary, status, probe_failed, last_probe_at, secret_configured, enabled, capabilities`（详情多配置字段，**无** secret 明文）。

Probe：用已存配置调 `AuthService` 最短换票；更新 `last_probe_*`；**不**写 call_logs（可临时 `log_sink=lambda **_: None` 或 context flag `skip_call_log`）。

入口处：`set_operator_name(user 的姓名或 login)`。

- [ ] **Step 1: API 契约测试（mock service / 权限）** — 至少覆盖：无权限 403、PUT 空 secret 保留、probe 不产生 call log、calls 分页字段

- [ ] **Step 2: 实现 endpoints + 挂路由**

- [ ] **Step 3: 跑测绿 + Commit**

```bash
git commit -m "feat(plugins): add portal plugin management APIs"
```

---

### Task 6: 菜单种子 + 权限文案 + 保留清理

**Files:**
- Modify: `app/services/menu_seed.py`（在 `menu:mcp_management` 后插入插件管理 page + view/edit elements）
- Modify: `scripts/gen_menu_seed_sql.py`（`INCREMENTAL_MIGRATIONS` 增加 `plugin-management`，targets 指向 V261/V161 **或** 若表迁移与菜单分文件则 `V262`/`V162`；推荐：**同文件** V261/V161 内用 `gen_menu_seed_sql` 标记块，表 DDL 手写在标记外）
- Modify: `app/services/permission_service.py`（`menu:plugin_management` / element 中文名）
- Modify: `app/services/ai/scheduler_service.py`（审计维护任务里调用 `prune_call_logs(30)`）
- Test: 既有 menu seed `--check`；补权限文案断言若已有类似测

- [ ] **Step 1: menu_seed 节点**

```python
BuiltinMenuNode(
    code="menu:plugin_management",
    node_type=NODE_PAGE,
    label="插件管理",
    parent_code="group:agent_platform",
    permission_code="menu:plugin_management",
    icon="plugin",  # 若无图标资源，复用现有接近图标 key，并在 Dashboard 图标映射补一项
    path="/dashboard/plugins",
    active_route_names="PluginManagement,PluginManagementDetail",
),
BuiltinMenuNode(code="element:plugin_management:view", node_type=NODE_ELEMENT, label="查看插件配置与调用日志", parent_code="menu:plugin_management"),
BuiltinMenuNode(code="element:plugin_management:edit", node_type=NODE_ELEMENT, label="编辑配置、启停与测试连接", parent_code="menu:plugin_management"),
```

- [ ] **Step 2: 登记 INCREMENTAL 并 `python scripts/gen_menu_seed_sql.py`，确认标记块写入迁移**

- [ ] **Step 3: scheduler 挂钩 30 天清理**

- [ ] **Step 4: Commit**

```bash
git commit -m "feat(plugins): seed plugin management menu and retention prune"
```

---

### Task 7: 前端全页

**Files:**
- Create: `frontend/src/views/PluginManagement.vue`
- Create: `frontend/src/api/plugins.ts`（list/get/put/probe/calls）
- Modify: `frontend/src/router/index.ts`（`plugins`、`plugins/:key`，`perm: menu:plugin_management`，**无** `userModeAllowed`）
- Test: `tests/frontend/test_plugin_management_contract.py`

**UI 要点（体验八条）：**
- 列表：卡片显示名称、简介、状态徽章、最近探测；点进详情
- 详情三 Tab：配置（表单+启停+保存+测试连接）、能力（只读表）、调用日志（筛选+分页；行点开抽屉看报文）
- 密钥输入：已配置时占位「已配置，留空则不修改」；失败/未配置人话提示
- 未配置时开关不可开到启用（或保存时拦截）

- [ ] **Step 1: 前端契约（读源码断言路由、perm、Tab 文案、API 路径）**

```python
def test_plugin_management_route_and_perm():
    router = Path("frontend/src/router/index.ts").read_text(encoding="utf-8")
    assert 'path: \'plugins\'' in router or 'path: "plugins"' in router
    assert "menu:plugin_management" in router
    assert "userModeAllowed" not in router.split("PluginManagement")[1][:400]
```

- [ ] **Step 2: 实现页面与 API 封装**

- [ ] **Step 3: `pytest --confcutdir=tests/frontend tests/frontend/test_plugin_management_contract.py -q` 绿**

- [ ] **Step 4: 类型检查**

```bash
cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b
```

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(plugins): add plugin management dashboard page"
```

---

### Task 8: 运行时配置接入 + CHECKLIST + 实机冒烟

**Files:**
- Modify: 业务取 OA host/凭证处（若已有 env 读取；改为 `resolve_runtime_config`；未启用时抛人话「请到插件管理启用 ecology10」）
- Modify: `tests/CHECKLIST.md`（表头下新增一行）
- Modify: 设计文档状态 → 实现中/已实现

- [ ] **Step 1: 找到当前 ecology10 host/凭证组装点，改为读 settings 服务；补一条服务测**

- [ ] **Step 2: 定向 pytest**

```bash
.venv/bin/python -m pytest --confcutdir=tests/plugins tests/plugins/test_registry_metadata.py tests/plugins/test_http_transport_call_log.py -q
.venv/bin/python -m pytest tests/services/test_plugin_settings_service.py tests/api/portal/test_plugins.py -q
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_plugin_management_contract.py -q
```

- [ ] **Step 3: `./dev.sh` 或等价重建；浏览器：侧栏可见 → 保存配置 → 测连接 → 触发一笔业务调用 → 日志可见；确认 probe 无日志行**

- [ ] **Step 4: CHECKLIST 登记 + Commit**

```bash
git commit -m "feat(plugins): wire runtime config and record checklist"
```

---

## Spec coverage（自检）

| 设计项 | Task |
| :--- | :--- |
| 菜单/权限/路由 | 6, 7 |
| 列表×详情全页三 Tab | 7 |
| settings 表与 API | 1, 3, 5 |
| 密钥不回显 / 空保留 | 3, 5 |
| probe + last_probe | 5 |
| 能力来自注册元数据 | 2, 7 |
| call logs 字段与原文/密钥例外 | 3, 4 |
| transport 埋点与错误路径 | 4 |
| 分页筛选 | 5, 7 |
| 30 天清理 | 6 |
| 未启用人话 | 8 |
| 非目标（市场/多租户/用户模式） | 不实现 |

## Placeholder scan

无 TBD；版本号实现时若 V261/V161 已被占用则顺延并改本计划文件名中的版本引用。
