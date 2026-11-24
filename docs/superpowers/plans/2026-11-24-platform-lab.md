# 平台能力验收台（Platform Lab）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地真实站内 App `platform-lab`：从应用中心打开；M1 完成 auth/app_center/events 矩阵试跑 + 剧本 P1/P2 真实多服务调用。

**Architecture:** 薄 Vue 壳 + 常量表描述「能力格/剧本步」；运行时只调已有 `appCenter` / `eventIngress`（及少量补齐）HTTP API。不新建后端业务服务；catalog 种子登记 `platform-lab`。

**Tech Stack:** Vue 3 + TypeScript + 现有 axios 封装；FastAPI 既有 Portal；pytest 前端契约（`--confcutdir=tests/frontend`）；MySQL/PG 增量迁移。

**Spec:** [`../specs/2026-11-24-platform-lab-design.md`](../specs/2026-11-24-platform-lab-design.md)（必读愿景、§0.1、§15–§18）  
**Inventory:** [`../specs/2026-11-24-platform-lab-api-inventory.md`](../specs/2026-11-24-platform-lab-api-inventory.md)

## Global Constraints

- Python ≤ 3.11 语法；前端不引入 React。
- **禁止**用前端 mock 冒充试跑成功（HTML 原型除外）。
- 开发分支：`dev-agentscope-mcp2.x`；测试补 `tests/CHECKLIST.md`；功能交付禁止只改业务不补测。
- M1 不做 P3/P4、不做全 inventory 覆盖率页。
- 路由 `apps/platform-lab` 必须写在 `apps/:slug` **之前**。

## File map

| 文件 | 职责 |
| --- | --- |
| `frontend/src/views/apps/PlatformLabApp.vue` | 双 Tab UI、试跑抽屉、剧本跑步 |
| `frontend/src/constants/platformLabCatalog.ts` | M1 矩阵格 + P1/P2 步骤元数据 |
| `frontend/src/api/appCenter.ts` | 若缺 `gate` 客户端方法则补齐 |
| `frontend/src/api/eventIngress.ts` | 已有 dry-run / inbound；复用 |
| `frontend/src/router/index.ts` | 注册路由 |
| `db-prod/V237-seed-platform-lab-app.sql` | MySQL 种子 |
| `db-prod-pg/V137-seed-platform-lab-app.sql` | PG 种子 |
| `tests/frontend/test_platform_lab_contract.py` | 契约 |
| `tests/CHECKLIST.md` | 交付登记 |

---

### Task 1: 前端契约（先红）

**Files:**
- Create: `tests/frontend/test_platform_lab_contract.py`
- Modify: （本任务不改业务代码）

**Interfaces:**
- Produces: 契约断言路由名、`PlatformLabApp`、双 Tab 文案、禁止 mock 成功的注释或 `真实` 关键字、catalog 常量文件路径存在（实现后变绿）

- [ ] **Step 1: 写契约文件**

```python
"""平台能力验收台 M1 前端契约。"""
from pathlib import Path
import pytest

pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
ROUTER = ROOT / "frontend/src/router/index.ts"
VIEW = ROOT / "frontend/src/views/apps/PlatformLabApp.vue"
CATALOG = ROOT / "frontend/src/constants/platformLabCatalog.ts"


def test_platform_lab_route_before_slug():
    src = ROUTER.read_text(encoding="utf-8")
    assert "apps/platform-lab" in src
    assert "AppPlatformLab" in src
    assert src.index("apps/platform-lab") < src.index("apps/:slug")


def test_platform_lab_view_has_matrix_and_scripts():
    text = VIEW.read_text(encoding="utf-8")
    assert "能力矩阵" in text
    assert "跨域剧本" in text
    assert "platformLabCatalog" in text or "PLATFORM_LAB" in text
    # 真实调用信号：必须引用 appCenter / eventIngress API
    assert "appCenterApi" in text or "appCenter" in text
    assert "eventIngress" in text or "eventIngressApi" in text


def test_platform_lab_catalog_m1_domains():
    text = CATALOG.read_text(encoding="utf-8")
    for key in ("app_center", "events", "auth"):
        assert key in text
    assert "P1" in text and "P2" in text
```

- [ ] **Step 2: 跑契约确认失败**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_platform_lab_contract.py -q
```

Expected: FAIL（文件/断言缺失）

- [ ] **Step 3: Commit**

```bash
git add tests/frontend/test_platform_lab_contract.py
git commit -m "$(cat <<'EOF'
test: add platform-lab M1 frontend contract (red)

EOF
)"
```

---

### Task 2: Catalog 常量 + 路由 + 空壳页面

**Files:**
- Create: `frontend/src/constants/platformLabCatalog.ts`
- Create: `frontend/src/views/apps/PlatformLabApp.vue`（先可跑通布局，试跑可先弹「未实现」但不得假绿）
- Modify: `frontend/src/router/index.ts`

**Interfaces:**
- Produces: `PLATFORM_LAB_DOMAINS`, `PLATFORM_LAB_CELLS`, `PLATFORM_LAB_SCRIPTS`；路由 `AppPlatformLab`

- [ ] **Step 1: 写 `platformLabCatalog.ts`**

导出类型与 M1 数据，示例结构：

```ts
export type LabPlane = 'portal' | 'v1'
export interface LabCell {
  id: string
  domain: 'auth' | 'app_center' | 'events'
  name: string
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  pathTemplate: string  // e.g. /api/portal/app-center/apps/{app_id}/gate
  plane: LabPlane
  sampleBody?: Record<string, unknown>
}
export interface LabScriptStep {
  id: string
  title: string
  cellId: string  // 引用 LabCell.id；或特殊 runner
}
export const PLATFORM_LAB_SCRIPTS = [
  { id: 'P1', name: '通道② gate→invoke→outcome', steps: [/*...*/] },
  { id: 'P2', name: '事件 dry-run→入站→结局', steps: [/*...*/] },
] as const
```

至少包含格子：`auth.health` 或 me、`app_center.list`、`app_center.gate`、`app_center.invoke`、`app_center.invoke_get`、`events.sources`、`events.dry_run`、`events.inbound_list`、`events.inbound_get`。

- [ ] **Step 2: 路由**

在 `apps/expense` 块后、`apps/:slug` 前增加：

```ts
{
  path: 'apps/platform-lab',
  name: 'AppPlatformLab',
  component: () => import('../views/apps/PlatformLabApp.vue'),
  meta: { title: '平台能力验收台' },
},
```

- [ ] **Step 3: 页面骨架**

`PlatformLabApp.vue`：顶栏标题「平台能力验收台」、Tab「能力矩阵」「跨域剧本」、左侧域/剧本列表、主区表格、右侧/抽屉结果区占位。样式对齐现有 App 壳（参考 `ExpenseAnalysisApp.vue` 密度，不要营销页）。

- [ ] **Step 4: 再跑契约**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_platform_lab_contract.py -q
```

Expected: 路由与文件相关断言变绿；若仍要求 API 接线，允许本任务先 `import` api 模块占位。

- [ ] **Step 5: Commit**

```bash
git add frontend/src/constants/platformLabCatalog.ts frontend/src/views/apps/PlatformLabApp.vue frontend/src/router/index.ts
git commit -m "$(cat <<'EOF'
feat: scaffold platform-lab route, catalog, and shell UI

EOF
)"
```

---

### Task 3: 矩阵真实试跑（app_center + events + auth）

**Files:**
- Modify: `frontend/src/views/apps/PlatformLabApp.vue`
- Modify: `frontend/src/api/appCenter.ts`（补 `gateApp` 若缺失）
- Test: 契约可加「不得出现 mockSuccess / fakePass」类断言（可选）

**Interfaces:**
- Consumes: `appCenterApi.adminListApps` / `listApps`、`setListing` 等已有；`eventIngressApi.listSources`、`dryRun`、`listInbound`、`getInbound`
- Produces: UI 函数 `runCell(cell, pathParams, body)` → 真实 axios；结果写入 `lastResult`

- [ ] **Step 1: 确认/补齐 API 客户端**

在 `appCenter.ts` 增加（若无）：

```ts
async gateApp(appId: string, require_agent_binding = false) {
  const { data } = await axios.post(
    `/api/portal/app-center/apps/${encodeURIComponent(appId)}/gate`,
    { require_agent_binding },
  )
  return data?.data ?? data
},
```

invoke / getInvokeResult 已存在则直接用。

- [ ] **Step 2: 实现 `runCell`**

- 用登录会话调 Portal。  
- 将 `{app_id}` / `{source_id}` / `{event_id}` / `{execution_id}` 从表单或上一步上下文替换。  
- 记录：`startedAt`、`durationMs`、`statusCode`、`body`、错误。  
- UI：只有 HTTP 成功才绿；4xx/5xx/网络错误红。

- [ ] **Step 3: 矩阵表绑定**

选择域 → 列出 cells →「试跑」打开抽屉 → 可编辑 JSON body → 运行 → 展示响应。

- [ ] **Step 4: 手工烟测**

登录本地 `./dev.sh` 环境，跑 MX-01、MX-02、MX-03（§18）。

- [ ] **Step 5: Commit**

```bash
git add frontend/src/api/appCenter.ts frontend/src/views/apps/PlatformLabApp.vue
git commit -m "$(cat <<'EOF'
feat: wire platform-lab matrix cells to real portal APIs

EOF
)"
```

---

### Task 4: 剧本 P1 / P2 真实串联

**Files:**
- Modify: `frontend/src/views/apps/PlatformLabApp.vue`
- Modify: `frontend/src/constants/platformLabCatalog.ts`（步骤与 cell 对齐）

**Interfaces:**
- Produces: `runScript(scriptId)`：逐步调用；上下文对象 `{ appId, executionId, sourceId, eventId }`

- [ ] **Step 1: P1 runner**

默认 `appId = 'expense'`（可改）。顺序：gate(`require_agent_binding: true`) → invoke → 轮询 getInvokeResult（间隔 1s，最多 30 次或至终态）。每步把响应写入日志；失败停止。

- [ ] **Step 2: P2 runner**

用户选择 `source_id`（先 listSources）→ dryRun(示例 body) → listInbound → 若能匹配到新事件则 getInbound；重放按钮可选调 `replay`。

- [ ] **Step 3: 关联 ID 芯片**

P1/P2 顶栏展示并复制 §17.5 所列 ID。

- [ ] **Step 4: 手工 SC-P1-01、SC-P2-01**

前置：expense 绑 Agent；事件来源可用；Redis 起。

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/apps/PlatformLabApp.vue frontend/src/constants/platformLabCatalog.ts
git commit -m "$(cat <<'EOF'
feat: platform-lab scripts P1/P2 with real multi-step API calls

EOF
)"
```

---

### Task 5: Catalog 种子迁移 + 发现面可打开

**Files:**
- Create: `db-prod/V237-seed-platform-lab-app.sql`
- Create: `db-prod-pg/V137-seed-platform-lab-app.sql`
- Modify: `tests/frontend/test_platform_lab_contract.py`（断言迁移文件存在且含 `platform-lab`）
- Modify: `tests/CHECKLIST.md`

**Interfaces:**
- Produces: `ai_app_catalog` 行 `app_id=platform-lab`，`path=/dashboard/apps/platform-lab`，`listing_status=published`

- [ ] **Step 1: 写 MySQL 种子**（幂等 `WHERE NOT EXISTS`）

字段对齐 V233 插入风格，并带 Phase2 列若表已扩展：

```sql
-- V237-seed-platform-lab-app.sql
SET NAMES utf8mb4;
INSERT INTO ai_app_catalog
  (app_id, name, description, full_description, category, keywords_json, capabilities_json,
   path, icon, tone, publisher, permissions_hint, listing_status, runtime_enabled,
   bound_agent_id, app_type, sort_order)
SELECT 'platform-lab', '平台能力验收台',
       '走通应用中心 · 按场景测数字员工平台 API',
       '真实多服务验收壳：矩阵试跑 + 跨域剧本。不替代各管理后台。',
       '运维工具', '["验收","API","应用中心","事件"]', '["Agent","事件"]',
       '/dashboard/apps/platform-lab', 'tools', 'slate', '平台内置',
       '建议管理员使用；试跑将调用真实平台 API。',
       'published', 1, NULL, 'internal', 5
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM ai_app_catalog c WHERE c.app_id = 'platform-lab');
```

PG 版用 `INSERT … SELECT … WHERE NOT EXISTS`，无 `FROM DUAL`。

- [ ] **Step 2: 契约断言迁移存在**

- [ ] **Step 3: 本地导入迁移后**，应用中心可见并打开（AC-01/02）

- [ ] **Step 4: CHECKLIST 表头下新增一行**（中文标题 + 英文短名、验证命令、状态、日期）

- [ ] **Step 5: vue-tsc + 契约**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_platform_lab_contract.py -q
cd frontend && npx vue-tsc --noEmit
```

- [ ] **Step 6: Commit**

```bash
git add db-prod/V237-seed-platform-lab-app.sql db-prod-pg/V137-seed-platform-lab-app.sql \
  tests/frontend/test_platform_lab_contract.py tests/CHECKLIST.md
git commit -m "$(cat <<'EOF'
feat: seed platform-lab catalog app and register checklist

EOF
)"
```

---

### Task 6: 重建与交付说明

**Files:**
- Modify: 设计稿修订记录可注明「M1 已实现」（若本迭代完成）

- [ ] **Step 1:** `./dev.sh -d` 重建前端并起服务  
- [ ] **Step 2:** 勾选设计 §18 用例表，把结果贴 PR  
- [ ] **Step 3:** PR 正文按 `PULL_REQUEST_TEMPLATE.md`；测试覆盖注明已更新 CHECKLIST  

---

## 风险与依赖

| 风险 | 缓解 |
| --- | --- |
| expense 未绑 Agent | SC-P1-01 失败属环境；UI 提示去管理台绑定 |
| 无 event-source | P2 空态引导去事件中心创建 |
| Redis 挂 | invoke 结果/事件队列失败原样展示 |
| 双装饰器 admin 路径 | 客户端统一走 `/admin/apps/...` 治理路径（已有） |

## 发给研发的最小阅读包

1. 本计划  
2. `specs/2026-11-24-platform-lab-design.md`（愿景 + §0.1 + §15–§18）  
3. `specs/2026-11-24-platform-lab-api-inventory.md`（查 path，不必通读）  
4. 参考实现：`ExpenseAnalysisApp.vue`（invoke 轮询）、`eventIngress.ts`（dry-run）
