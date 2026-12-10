# Ecology10 开放权限清单 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在插件管理 ecology10 详情页增加可定制的「开放权限」Tab，与「能力」独立，默认对齐部署说明第 2 节接口表。

**Architecture:** 复用 `PluginCapability` 条目结构；`PluginMeta.open_permissions` 提供默认；`ai_plugin_settings.open_permissions_json` 存定制；Portal `PUT .../open-permissions` + 前端 Tab 与能力页同构。运行时不读该清单。

**Tech Stack:** FastAPI、SQLAlchemy、Vue 3、pytest 契约测试、PostgreSQL/MySQL 成对迁移。

## Global Constraints

- 与能力清单数据互不影响；不扩展主 `PUT /{plugin_key}` 的 open_permissions 字段。
- 迁移：`db-prod-pg/V169-plugin-open-permissions.sql`、`db-prod/V269-plugin-open-permissions.sql`。
- 默认清单对齐部署说明第 2 节（含 `getBaseInfoByCondition`）。
- 功能交付补测并更新 `tests/CHECKLIST.md`；只跑相关定向用例。
- 用户未要求时不 git commit。

---

## File map

| 文件 | 职责 |
| :--- | :--- |
| `app/plugins/runtime/metadata.py` | `PluginMeta.open_permissions` |
| `app/plugins/ecology10/plugin.py` | 默认开放权限列表 |
| `db-prod-pg/V169-...` / `db-prod/V269-...` | 加列 |
| `app/models/plugin_settings.py` | ORM 列 |
| `app/services/plugin_settings_service.py` | resolve / upsert / serialize |
| `app/api/portal/endpoints/plugins.py` | PUT open-permissions |
| `frontend/src/api/plugins.ts` | 类型与 API |
| `frontend/src/views/PluginManagement.vue` | Tab UI |
| `tests/...` | 服务 / 元数据 / API / 前端契约 |

---

### Task 1: 元数据默认清单 + 注册表测试

**Files:**
- Modify: `app/plugins/runtime/metadata.py`
- Modify: `app/plugins/ecology10/plugin.py`
- Modify: `tests/plugins/test_registry_metadata.py`

- [x] **Step 1: 写失败测试** — 断言 `open_permissions` 含 access_token、待办列表、getWorkflowRequest、submit/reject、getBaseInfoByCondition

- [x] **Step 2: 跑测确认红**  
  ` .venv/bin/python -m pytest --confcutdir=tests/plugins tests/plugins/test_registry_metadata.py -q`

- [x] **Step 3: 实现** — `PluginMeta` 增加 `open_permissions`；ecology10 写入与部署说明第 2 节一致的列表（名称可用部署说明「开放平台接口名称」）

- [x] **Step 4: 跑测绿**

---

### Task 2: 迁移 + ORM + service resolve/upsert

**Files:**
- Create: `db-prod-pg/V169-plugin-open-permissions.sql`
- Create: `db-prod/V269-plugin-open-permissions.sql`
- Modify: `app/models/plugin_settings.py`
- Modify: `app/services/plugin_settings_service.py`
- Modify: `tests/services/test_plugin_settings_service.py`

- [x] **Step 1: 写失败测试** — `resolve_open_permissions` 默认 / 定制；定制能力不影响开放权限

- [x] **Step 2: 跑测红**

- [x] **Step 3: 实现** — 列 `open_permissions_json`；`default_open_permissions` / `resolve_open_permissions`；`upsert_setting` 增加 `open_permissions` / `reset_open_permissions`；`serialize_setting` 带出字段；normalize 复用 `normalize_capabilities`

- [x] **Step 4: 跑测绿**；开发库执行 MySQL V269（本机 DATABASE_TYPE=mysql）

---

### Task 3: Portal API + 契约

**Files:**
- Modify: `app/api/portal/endpoints/plugins.py`
- Modify: `tests/api/portal/test_plugins_contract.py`

- [x] **Step 1: 契约测试加** `/{plugin_key}/open-permissions`

- [x] **Step 2: 实现** `PUT` 专用 endpoint + `PluginOpenPermissionsUpdateRequest`

- [x] **Step 3: 跑测绿**

---

### Task 4: 前端 API + Tab + 契约 + CHECKLIST

**Files:**
- Modify: `frontend/src/api/plugins.ts`
- Modify: `frontend/src/views/PluginManagement.vue`
- Modify: `tests/frontend/test_plugin_management_contract.py`
- Modify: `tests/CHECKLIST.md`

- [x] **Step 1: 前端契约加「开放权限」、`/open-permissions`、`保存开放权限` 等标识**

- [x] **Step 2: 实现 API 与 Vue Tab（对齐能力交互：Modal 编辑、保存、恢复默认）**

- [x] **Step 3: 跑相关测试并登记 CHECKLIST**

```bash
.venv/bin/python -m pytest --confcutdir=tests/plugins tests/plugins/test_registry_metadata.py -q
.venv/bin/python -m pytest tests/services/test_plugin_settings_service.py -q
.venv/bin/python -m pytest tests/api/portal/test_plugins_contract.py -q
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_plugin_management_contract.py -q
```

---

## Spec coverage

| Spec 项 | Task |
| :--- | :--- |
| 独立 Tab「开放权限」 | 4 |
| 默认同部署说明第 2 节 | 1 |
| 可定制 + 恢复默认 | 2–4 |
| 与能力独立 | 2 |
| 专用 PUT、不扩主 PUT | 3 |
| 不改运行时调用 | （无 task，明确非目标） |
| CHECKLIST + 定向测 | 4 |
