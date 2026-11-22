# 应用中心 Phase 1（app_catalog 生产化）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按已评审 ADR 把应用中心从 Phase 0「代码 catalog + 最小门禁」推进到 Phase 1：库表 `app_catalog`、草稿→上架/下架、运行停用分立、双库迁移、管理台可运营、用户目录读服务端；并附多环境上线核对清单。

**Architecture:** 发现态（`listing_status`）与运行态（`runtime_enabled`）分列存于 `ai_app_catalog`；门禁与 invoke 读库（失败时回退内置种子，便于迁移未跑）；管理 API 扩展上下架/绑定/排序；用户目录 API 只返回已上架项，并按 `element:app_center:open*` 过滤。

**Tech Stack:** FastAPI + SQLAlchemy 2 异步；MySQL `db-prod/V233` + PG `db-prod-pg/V133`；Vue 3 管理台/目录；pytest `no_infrastructure` + 可选 DB 测。

## Global Constraints

- Python 3.11；禁止 3.12+ 语法。
- MySQL / PG 迁移成对、不混用；幂等 `IF NOT EXISTS`。
- 目录下架 ≠ 运行停用（ADR §3.6）。
- 不引入商店四件套；不做外链 SSO。
- 不代跑 `./dev.sh`；补测并更新 `tests/CHECKLIST.md`。
- Spec：`docs/superpowers/specs/2026-11-20-app-center-mozi-design.md` §5/§6/§3.6/§3.7/§8.3 Phase 1。

---

## File map

| 文件 | 职责 |
| --- | --- |
| `db-prod/V233-create-app-catalog.sql` | MySQL 建表 + 种子 |
| `db-prod-pg/V133-create-app-catalog.sql` | PG 同义 |
| `app/models/app_catalog.py` | ORM |
| `app/services/app_center/catalog_store.py` | 读库 / 写库 / 种子同步 |
| `app/services/app_center/catalog.py` | `AppRecord` 与 get/list 改为优先 DB |
| `app/api/portal/endpoints/app_center.py` | 用户目录 + 管理上下架/绑定 |
| `frontend/src/views/AppCenterAdmin.vue` | 上架/下架/绑定 Agent |
| `frontend/src/views/AppCenter.vue` | 目录改读 API |
| `docs/release/app-center-phase1-golive.md` | 多库/目录/安全上线核对 |
| `tests/services/app_center/test_catalog_store.py` 等 | 契约与行为 |

---

### Task 1: `ai_app_catalog` 双库表 + ORM

**Files:**
- Create: `db-prod/V233-create-app-catalog.sql`
- Create: `db-prod-pg/V133-create-app-catalog.sql`
- Create: `app/models/app_catalog.py`
- Modify: `app/models/__init__.py`（若项目统一导出）
- Test: `tests/services/app_center/test_app_catalog_model_contract.py`

**Produces:**
- 表名 `ai_app_catalog`
- 列：`id`, `app_id` UNIQUE, `name`, `description`, `full_description`, `category`, `keywords_json`, `capabilities_json`, `path`, `icon`, `tone`, `publisher`, `permissions_hint`, `listing_status` (`draft`|`published`|`unpublished`), `runtime_enabled` TINYINT/BOOL, `bound_agent_id`, `sort_order`, `created_at`, `updated_at`
- 种子：与当前前端四应用对齐；`expense`/`approval` 为 `published`，占位为 `draft` 或 `published`+示意文案按现网

- [x] **Step 1: 写契约测试（断言迁移 SQL 与 ORM 字段名）**
- [x] **Step 2: 写 MySQL + PG 迁移（IF NOT EXISTS + 幂等种子 INSERT）**
- [x] **Step 3: 写 ORM 模型**
- [x] **Step 4: 跑契约测试绿**
- [x] **Step 5: 本地 PG 导入 V133**

---

### Task 2: CatalogStore — 读库优先 + 运行/上架分立

**Files:**
- Create: `app/services/app_center/catalog_store.py`
- Modify: `app/services/app_center/catalog.py`
- Test: `tests/services/app_center/test_catalog_store.py`

**Produces:**
- `async def load_app_record(app_id) -> Optional[AppRecord]`
- `async def list_published_for_user(...)` / `list_all_for_admin()`
- `set_listing_status` / `set_runtime_enabled` / `set_bound_agent` 写库
- 内存 `_DEFAULT_APPS` 仅作迁移前回退与单测

- [x] **Step 1: 红测：published 才进用户列表；unpublished 仍可按 id 查到但目录不展示；runtime_enabled=false 触发门禁**
- [x] **Step 2: 实现 store + 改 `get_app_record`/`list` 异步路径**
- [x] **Step 3: 绿测；门禁仍走 `assert_app_callable_async`**

---

### Task 3: 管理 API — 上架/下架/绑定/排序

**Files:**
- Modify: `app/api/portal/endpoints/app_center.py`
- Modify: `frontend/src/api/appCenter.ts`
- Modify: `frontend/src/views/AppCenterAdmin.vue`
- Test: `tests/api/portal/test_app_center_admin_api.py`（或服务层测 + 前端契约）

**Produces:**
- `PATCH /apps/{app_id}/listing` `{ listing_status }`
- `PATCH /apps/{app_id}/binding` `{ bound_agent_id }`
- 既有 `PATCH .../runtime` 改为写表（并兼容清 `system_configs` 覆盖或双写一期）

- [x] **Step 1: 红测 API 行为**
- [x] **Step 2: 实现 + 管理台 UI**
- [x] **Step 3: 绿测 + 前端契约**

---

### Task 4: 用户目录读服务端 + 可见/可开过滤

**Files:**
- Modify: `app/api/portal/endpoints/app_center.py`（`GET /apps` 返回目录展示字段）
- Modify: `frontend/src/views/AppCenter.vue`
- Modify: `frontend/src/constants/appCenterCatalog.ts`（保留类型/常用键；数据源改 API）
- Test: `tests/frontend/test_app_center_contract.py` + 服务测

**Produces:**
- 目录只展示 `listing_status=published`
- 非 admin：无 `element:app_center:open` / `…:open:{app_id}` 则卡片不可开或过滤（与 ADR §3.7 Phase 1 对齐；实现选「过滤 + 直链门禁」双拦）

- [x] **Step 1–3: TDD 落地**（目录读 API + open 过滤 + 前端改读服务端）

---

### Task 5: 生产上线核对清单（多库 / 目录 / 安全）

**Files:**
- Create: `docs/release/app-center-phase1-golive.md`
- Modify: `docs/superpowers/specs/2026-11-20-app-center-mozi-design.md` §8.3 勾选 Phase 1 进度
- Modify: `tests/CHECKLIST.md`

**Produces:** 可勾选项：
- 成对导入 V233/V133
- 配置目录与静态资源路径（部署机 `frontend/dist`）
- 绑定 Agent、权限码授予角色
- 安全冒烟：无 open、下架、停用、越权 app_id
- MySQL 与 PG 各验一遍或注明本环境库型

- [ ] **Step 1: 写清单**
- [ ] **Step 2: 按本机 PG 走通一遍并记录结果到 CHECKLIST**

---

## Spec coverage (self-check)

| ADR 项 | 任务 |
| --- | --- |
| §5 Phase 1 草稿→上架/下架 | T1–T3 |
| §6 `app_catalog` + 双库 | T1 |
| §3.6 目录下架 ≠ 运行停用 | T2–T3 |
| §3.7 可见/可开 Phase 1 | T4 |
| 多环境/安全上线 | T5 |
| 样板产品化 | **非本计划**（按用户指示后置） |
