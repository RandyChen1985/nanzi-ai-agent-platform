# 应用中心飞书双面 IA 成熟度对齐 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按已确认设计与原型，把用户「应用中心」改成飞书式工作台图标网格（点击直开），把「应用管理」改成列表 → 单应用配置页，复用现有 catalog / 门禁 / 审计 API，不新建表。

**Architecture:** 纯前端 IA 改造为主。用户目录继续 `GET /apps`；管理列表继续 `GET /admin/apps`；配置页调既有 `PATCH listing|runtime|binding` 与 `GET /admin/audit?app_id=`。新增子路由 `app-center-admin/:appId`；用户侧去掉研发三态徽标与必经抽屉。

**Tech Stack:** Vue 3 + TypeScript + Vite；现有 `appCenterApi`；pytest 前端契约（`--confcutdir=tests/frontend`）；无新后端迁移。

## Global Constraints

- Spec：`docs/superpowers/specs/2026-11-20-app-center-feishu-maturity-design.md`
- 原型：`prototypes/2026-11-20-app-center-feishu-maturity.html`
- 目录下架 ≠ 运行停用（ADR §3.6）不变。
- 不做商店四件套；不做部门/用户可用范围 picker（方案 3）。
- 用户可见文案禁止「通道②」「listing」「示意/占位」等研发黑话。
- 不代跑 `./dev.sh`；交付更新 `tests/CHECKLIST.md`。
- Python 3.11；前端改动后按约定跑契约；`vue-tsc` 有前端改动时跑。
- **未明确要求时不要 git commit**（本计划 Step「Commit」改为「暂存说明」；仅用户要求提交时再 commit）。

---

## File map

| 文件 | 职责 |
| --- | --- |
| `frontend/src/views/AppCenter.vue` | 工作台网格：常用置顶 + 按 category 分组；点击直开 |
| `frontend/src/views/AppCenterAdmin.vue` | 瘦身列表 + 筛选；「配置」跳转子路由 |
| `frontend/src/views/AppCenterAdminDetail.vue` | **新建** 单应用配置页 |
| `frontend/src/router/index.ts` | 注册 `app-center-admin/:appId` |
| `frontend/src/api/appCenter.ts` | 可选：按 id 从 admin 列表取行的 helper；审计已有 |
| `frontend/src/components/apps/AppCenterDetailDrawer.vue` | 不再挂主路径；可保留文件供后置 ⋯，或本轮停用引用 |
| `app/services/menu_seed.py` | `active_route_names` 含 `AppCenterAdminDetail` |
| `tests/frontend/test_app_center_contract.py` | 锁定网格 IA、配置路由、列表无堆控件 |
| `tests/CHECKLIST.md` | 交付登记 |

**不改：** `app/api/portal/endpoints/app_center.py`（除非发现缺 `app_id` 查询参数已有）、审计表迁移、各日抛壳业务页。

---

### Task 1: 契约先行（红）

**Files:**
- Modify: `tests/frontend/test_app_center_contract.py`
- Test: 同文件

**Produces:**
- 失败断言：用户页须含工作台网格结构标记；不得再要求「示意」徽标主路径 / 必经抽屉打开
- 失败断言：路由含 `app-center-admin/:appId` 与 `AppCenterAdminDetail`
- 失败断言：管理列表含「配置」跳转；`setListing`/`setRuntime`/`setBinding` 主调用在 Detail 页

- [x] **Step 1: 改写 / 新增契约测试**

在 `test_app_center_page_has_feishu_style_ia` 中改为断言：

```python
def test_app_center_page_has_feishu_style_ia():
    src = _read(APP_CENTER)
    assert "应用中心" in src
    assert "常用" in src
    # 工作台网格：按分类分区 + 磁贴直开
    assert "wb-section" in src or "app-tile" in src or "分组" in src or "categoryGroups" in src
    assert "launchApp" in src or "router.push" in src
    assert "AppCenterDetailDrawer" not in src  # 主路径不再挂抽屉
    for banned in ("付费", "评分", "评论", "安装审核", "演示视频", "示意", "占位"):
        # 「示意/占位」不得出现在用户页模板文案（常量种子另测）
        if banned in ("示意", "占位"):
            assert banned not in src
        else:
            assert banned not in src
```

新增：

```python
ADMIN_DETAIL = ROOT / "frontend/src/views/AppCenterAdminDetail.vue"

def test_router_registers_app_center_admin_detail():
    src = _read(ROUTER)
    assert "app-center-admin/:appId" in src or "app-center-admin/:app_id" in src
    assert "AppCenterAdminDetail" in src
    segment = src.split("AppCenterAdminDetail", 1)[0][-400:]
    assert "menu:app_center_admin" in segment or "AppCenterAdmin" in src

def test_app_center_admin_list_is_scan_only():
    view = _read(ADMIN_VIEW)
    assert "配置" in view
    assert "app-center-admin/" in view or "AppCenterAdminDetail" in view or "name: 'AppCenterAdminDetail'" in view
    # 列表页不应再内联调用上下架主按钮文案堆叠；允许刷新
    assert "操作记录" not in view  # 记录迁到配置页

def test_app_center_admin_detail_wires_governance():
    src = _read(ADMIN_DETAIL)
    assert "setListing" in src or "listing_status" in src
    assert "setRuntime" in src or "runtime_enabled" in src
    assert "setBinding" in src or "bound_agent_id" in src
    assert "adminListAudit" in src or "操作记录" in src
    assert "已启用" in src or "runtime" in src.lower()
```

- [x] **Step 2: 跑测确认红**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_app_center_contract.py -q
```

Expected: FAIL（缺 Detail 文件 / 用户页仍挂抽屉 / 列表仍含操作记录等）

- [x] **Step 3: 暂不 commit**（等 Task 2–4 绿后再由用户决定提交）

---

### Task 2: 用户侧工作台网格

**Files:**
- Modify: `frontend/src/views/AppCenter.vue`（重写 template + script 布局）
- Modify: `frontend/src/api/appCenter.ts`（`mapRecordToAppCenterItem` 可保留 status 字段但不在用户 UI 使用）
- Test: `tests/frontend/test_app_center_contract.py`（Task 1 用户侧断言变绿）

**Interfaces:**
- Consumes: `appCenterApi.listApps`, `mapRecordToAppCenterItem`, `loadPinnedAppIds` / `savePinnedAppIds`, `AppCenterIconGlyph`
- Produces: `launchApp(app)` 直接 `router.push(app.path)`；`categoryGroups: { category, apps }[]`；常用区 `pinnedApps`

- [x] **Step 1: 重写 `AppCenter.vue` 结构（对齐原型 tab①）**

关键行为（实现须满足）：

```ts
const pinnedApps = computed(() =>
  catalog.value.filter((a) => pinnedSet.value.has(a.id)),
)

const categoryGroups = computed(() => {
  const map = new Map<string, AppCenterItem[]>()
  for (const app of catalog.value) {
    if (!matchesAppCenterQuery(app, query.value)) continue
    const cat = app.category || '未分类'
    if (!map.has(cat)) map.set(cat, [])
    map.get(cat)!.push(app)
  }
  return [...map.entries()].map(([category, apps]) => ({ category, apps }))
})

function launchApp(app: AppCenterItem) {
  if (app.openable === false) {
    showToast('暂不可用', 'error') // 或现有 toast
    return
  }
  void router.push(app.path)
}
```

模板要点：

- 顶栏：标题「应用中心」+ 副标题「企业场景应用」+ 搜索
- `常用` 分区：仅当 `pinnedApps.length` 或始终显示空态提示
- `v-for="group in categoryGroups"` → 分组标题 + `grid` 磁贴
- 磁贴：`AppCenterIconGlyph` + `app.name`；`@click="launchApp(app)"`
- **删除** `AppCenterDetailDrawer` 引用与权限说明条
- 可选：磁贴右上角小钉按钮 `@click.stop` 切换常用（满足「钉到常用」不经抽屉）

- [x] **Step 2: 跑用户相关契约**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend \
  tests/frontend/test_app_center_contract.py::test_app_center_page_has_feishu_style_ia \
  tests/frontend/test_app_center_contract.py::test_detail_drawer_primary_cta_and_pin -q
```

处理：`test_detail_drawer_primary_cta_and_pin` —— 若抽屉不再挂主路径，**改写**为「抽屉组件文件可保留但用户页不引用」或删除该测试，改为 `test_app_center_pin_without_drawer`（断言 `AppCenter.vue` 含 `togglePin` / `savePinnedAppIds`）。

- [x] **Step 3: 确认用户页无「示意」「占位」字面量**

若种子常量仍含「示意」不影响；用户 SFC 模板与 script 字符串不得含。

---

### Task 3: 路由 + 管理列表瘦身

**Files:**
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/views/AppCenterAdmin.vue`
- Modify: `app/services/menu_seed.py`（`active_route_names="AppCenterAdmin,AppCenterAdminDetail"`）
- Create: `frontend/src/views/AppCenterAdminDetail.vue`（可先骨架：读 `route.params.appId`、返回链接、占位区块）
- Test: `test_router_registers_app_center_admin_detail`、`test_app_center_admin_list_is_scan_only`

**Produces:**
- 路由名 `AppCenterAdminDetail`，path `app-center-admin/:appId`，`meta.perm: 'menu:app_center_admin'`
- 列表「配置」→ `router.push({ name: 'AppCenterAdminDetail', params: { appId: row.app_id } })`

- [x] **Step 1: 注册子路由（紧挨现有 admin 路由之后）**

```ts
{
  path: 'app-center-admin/:appId',
  name: 'AppCenterAdminDetail',
  component: () => import('../views/AppCenterAdminDetail.vue'),
  meta: { perm: 'menu:app_center_admin', title: '应用配置' },
},
```

注意：`:appId` 路由必须写在会吞路径的通配之前；与 `app-center-admin` 静态段并存时，Vue Router 按静态优先匹配列表，动态匹配详情。

- [x] **Step 2: 列表页去掉行内上架/启停/绑定输入与整块操作记录**

保留：搜索、状态 chip 筛选、表格扫视列、配置按钮、刷新。

筛选逻辑示例：

```ts
type Filter = 'all' | 'runtime_on' | 'runtime_off' | 'published' | 'not_published'

const filtered = computed(() => {
  let rows = items.value
  const q = query.value.trim().toLowerCase()
  if (q) {
    rows = rows.filter(
      (r) =>
        r.name.toLowerCase().includes(q) ||
        r.app_id.toLowerCase().includes(q),
    )
  }
  switch (filter.value) {
    case 'runtime_on':
      return rows.filter((r) => r.runtime_enabled)
    case 'runtime_off':
      return rows.filter((r) => !r.runtime_enabled)
    case 'published':
      return rows.filter((r) => r.listing_status === 'published')
    case 'not_published':
      return rows.filter((r) => r.listing_status !== 'published')
    default:
      return rows
  }
})
```

- [x] **Step 3: 创建 `AppCenterAdminDetail.vue` 骨架**

```vue
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { appCenterApi, type AppCenterRecord } from '../api/appCenter'

const route = useRoute()
const router = useRouter()
const appId = String(route.params.appId || '')
const row = ref<AppCenterRecord | null>(null)
const loading = ref(true)

onMounted(async () => {
  const data = await appCenterApi.adminListApps()
  row.value = (data.items || []).find((i) => i.app_id === appId) || null
  loading.value = false
  if (!row.value) {
    // toast 后
    void router.replace({ name: 'AppCenterAdmin' })
  }
})
</script>
```

面包屑：应用管理 → 当前名称。

- [x] **Step 4: 更新 `menu_seed` active_route_names**

```python
active_route_names="AppCenterAdmin,AppCenterAdminDetail",
```

若有 `gen_menu_seed_sql.py --check`，跑一次确认。

- [x] **Step 5: 跑路由/列表契约至绿（Detail 治理断言仍可红）**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend \
  tests/frontend/test_app_center_contract.py::test_router_registers_app_center_admin_detail \
  tests/frontend/test_app_center_contract.py::test_app_center_admin_list_is_scan_only \
  tests/frontend/test_app_center_contract.py::test_app_center_admin_page_lists_and_toggles -q
```

同步改 `test_app_center_admin_page_lists_and_toggles`：列表不再要求 `setListing`/`setRuntime` 在 Admin.vue，改为要求 Detail 存在或列表仅 `adminListApps`。

---

### Task 4: 配置页接治理 API

**Files:**
- Modify: `frontend/src/views/AppCenterAdminDetail.vue`（完整区块）
- Test: `test_app_center_admin_detail_wires_governance`

**Produces:**
- 页头运行开关 → `appCenterApi.setRuntime`
- 目录分段 → `setListing`
- 能力绑定 → `setBinding`（输入或「更换」弹层：最小实现可用单行输入 + 保存/解绑）
- 侧栏操作记录 → `adminListAudit({ app_id: appId, limit: 40 })`
- 可用范围：只读展示「全部可开角色」+ 展示 `open_permission` / 固定文案「请在角色管理中授予 element:app_center:open」；**不**假装可写部门树
- 安全核对：本地 `ref` checkbox，不落库

- [x] **Step 1: 按原型 tab③ 填齐 template 分区**（基本信息 / 目录上架 / 可用范围 / 能力绑定 / 侧栏）

- [x] **Step 2: 变更成功后刷新 `row` 与 `loadAudit()`**

- [x] **Step 3: 跑全文件契约**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_app_center_contract.py -q
```

Expected: 全部 passed

- [x] **Step 4: 类型检查**

```bash
cd frontend && npx vue-tsc --noEmit
```

Expected: 本改动文件无新增错误（相对仓库基线）

---

### Task 5: 交付登记与文档勾选

**Files:**
- Modify: `tests/CHECKLIST.md`（表头下新增一行）
- Modify: `docs/superpowers/specs/2026-11-20-app-center-feishu-maturity-design.md`（状态改为「实现中/已落地」按实际）
- Optional: `docs/release/app-center-phase1-golive.md` 补一句「管理入口为列表+配置页」

- [x] **Step 1: CHECKLIST 登记**（中文标题 + 英文短名、改动文件、验证命令与 passed 数、未跑全量、日期）

- [x] **Step 2: 汇报用户自行 `./dev.sh` 验收点**

验收点：

1. `/dashboard/app-center` 网格直开费用分析  
2. `/dashboard/app-center-admin` 点配置进入详情  
3. 启停 / 上架 / 绑定后侧栏操作记录有新行  

- [x] **Step 3: 仅当用户要求时再 git commit**

---

## Spec coverage（自检）

| Spec 要求 | Task |
| --- | --- |
| 用户网格 + 直开 | T2 |
| 去掉用户侧研发徽标 / 说明条 / 必经抽屉 | T1+T2 |
| 常用置顶分区 | T2 |
| 管理列表扫视 | T3 |
| 单应用配置页分区 + 审计 | T4 |
| 复用 API、无新表 | 全局（不新增后端 Task） |
| 可用范围诚实降级 | T4 |
| 契约 + CHECKLIST | T1+T5 |
| 不做方案 3 / 商店 | 全局约束 |

## Placeholder scan

无 TBD；Commit 步骤已改为「用户要求才提交」。
