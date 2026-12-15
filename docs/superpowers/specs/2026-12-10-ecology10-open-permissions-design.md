# Ecology10 开放权限清单设计

日期：2026-12-10  
范围：插件管理 → 泛微 Ecology10 OpenAPI 详情页新增「开放权限」Tab；与现有「能力」清单独立、可定制。

## 1. 背景与目标

插件详情已有「能力」Tab，展示本平台封装的 OpenAPI 接口清单（模块 / 名称 / 方法 / 路径），可定制并恢复默认。运维与 OA 管理员还需要一份**面向泛微开放平台授权**的对照清单：在 Ecology 开放应用里应放行哪些接口。

目标：

- 在插件详情增加独立 Tab「开放权限」
- 默认内容对齐《Mozi与智能审批中心部署说明》第 2 节接口表
- 支持增删改保存与「恢复默认」，行为对齐「能力」
- 与「能力」数据互不影响；运行时不按该清单发请求或拦截调用

## 2. 界面

Tab 顺序：**配置 → 能力 → 调用日志 → 开放权限**。

文案定位：给 OA 管理员对照「Ecology 开放平台要给当前应用开哪些接口」。页顶一句说明，例如：

> 以下接口需在泛微开放平台对当前应用授权；与「能力」清单相互独立。

表格与交互对齐「能力」：

| 列 | 说明 |
| :--- | :--- |
| 模块 | 如认证、工作流程、文件、部门、人员 |
| 名称 | 开放平台侧可读名称 |
| 方法 | GET / POST / PUT / DELETE / PATCH / HEAD |
| 路径 | 相对开放平台的接口路径 |

- 未定制：提示「当前使用插件默认清单」
- 保存后：提示「当前为定制清单」；可「恢复默认」
- 权限码不变：`element:plugin_management:view` / `edit`

## 3. 数据模型

### 3.1 注册元数据

在 `PluginMeta` 增加：

```text
open_permissions: List[PluginCapability]  # 复用 module/name/method/path
```

ecology10 在 `ECOLOGY10_META.open_permissions` 写入默认清单，内容对齐部署说明第 2 节（含认证、待办、已办含未归档 `getHandled*`、已归档已办 `getProcessed*`、工作流类型、`getBaseInfoByCondition`、节点信息、流程详情、签字意见、可退回节点、同意/退回、文件下载、部门、人员相关接口）。与 `capabilities` **分开维护，不自动同步**。

### 3.2 库表

`ai_plugin_settings` 新增可空 JSON 列 `open_permissions_json`：

| 值 | 含义 |
| :--- | :--- |
| `NULL` | 使用元数据默认清单 |
| 非空数组 | 定制清单 |
| 「恢复默认」 | 写回 `NULL` |

迁移成对新增（与 `capabilities_json` 同风格）：

- `db-prod-pg/V169-plugin-open-permissions.sql`
- `db-prod/V269-plugin-open-permissions.sql`

### 3.3 解析与序列化

平行于能力：

- `default_open_permissions(plugin_key)`
- `resolve_open_permissions(plugin_key, row)` → `(list, customized)`
- 条目校验复用与能力相同的规则（模块、名称、方法、路径必填；方法白名单）

详情序列化增加：

- `open_permissions`
- `open_permissions_customized`

列表接口可不带开放权限全文（与能力一致：列表可不 `include` 明细）。

## 4. API

权限依赖与现有插件管理一致。

- **本期只实现专用接口** `PUT /portal/.../plugins/{plugin_key}/open-permissions`  
  Body：`{ "open_permissions": [...], "reset": false }`  
  `reset: true` 时清空定制（`open_permissions_json = NULL`），忽略 body 中的数组。  
- 现有 `PUT /{plugin_key}` **本期不扩展** `open_permissions` 字段（能力侧虽有对称字段，开放权限只走专用 endpoint，避免配置保存误带清单）。

条目 schema 与能力相同：`module` / `name` / `method` / `path`。

## 5. 前端

`frontend/src/views/PluginManagement.vue`：

- 增加 Tab「开放权限」
- 表格 + 编辑器交互对齐能力页（可抽公共小组件，也可先复制再改文案；优先行为一致、改动可控）
- 保存调用 `PUT .../open-permissions`；恢复默认传 `reset: true`

## 6. 非目标

- 不改 HTTP transport / FlowService 等运行时调用路径
- 不按开放权限清单拦截或放行实际请求
- 不做「探测 OA 是否已授权某接口」
- 不自动把能力清单同步为开放权限（或反向同步）
- 本期不要求同步改部署说明 HTML（默认清单以代码元数据为准；部署说明已有同表可作对照源）

## 7. 测试与验收

### 7.1 自动化

- 服务：`resolve` / `normalize` / `reset`；与能力互不影响
- API 契约：存在 `/{plugin_key}/open-permissions`
- 前端契约：Tab「开放权限」、保存/恢复相关标识
- 元数据：ecology10 默认 `open_permissions` 含关键路径（至少：access_token、待办列表、`getWorkflowRequest`、submit/reject、`getBaseInfoByCondition`）
- 更新 `tests/CHECKLIST.md`
- 只跑相关定向用例，不跑全量

### 7.2 手工验收

1. 打开 ecology10 详情 →「开放权限」可见默认清单  
2. 改一条并保存 → 刷新仍在，且为定制态  
3. 恢复默认 → 回到元数据清单  
4. 「能力」内容全程不变  

## 8. 实现顺序建议

1. 元数据 + PG/MySQL 迁移 + model  
2. service resolve/upsert + Portal API  
3. 前端 Tab  
4. 定向测试 + CHECKLIST  
