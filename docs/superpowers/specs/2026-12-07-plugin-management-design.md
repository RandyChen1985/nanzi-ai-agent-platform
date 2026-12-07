# 插件管理设计（Plugin Management）

日期：2026-12-07  
状态：已实现（本地定向测通过）；实现计划见 `docs/superpowers/plans/2026-12-07-plugin-management.md`  
范围：侧栏「智能体开发平台 → 插件管理」；目录 + 配置启停 + 探测 + 能力清单 + 业务调用流水（原文报文）

## 1. 背景与目标

`app/plugins` 已有 ecology10（泛微 E10 OpenAPI 同构客户端）与 `runtime` 注册表，但无管理 UI。需要在控制台提供与 MCP 工具集同级的管理入口，把内置插件「配得上、开得了、调得通、查得到日志」。

成功标准见第 8 节验收。

## 2. 方案选择

采用方案 **B（对齐 MCP：目录 + 详情）**：

- 多插件列表架子；本期交付 **ecology10** 一家的完整配置与日志
- 不做成插件市场（无上传/安装包）
- **交互形态**：独立全页（`/dashboard/plugins`），列表 → 点进详情区/子路由；**不用**整页抽屉顶替 MCP 式全页。详情内「调用日志行」可用侧抽屉看报文全文

## 3. 菜单与权限

| 项 | 值 |
| :--- | :--- |
| 分组 | 智能体开发平台 |
| 菜单名 | 插件管理 |
| 路由 | `/dashboard/plugins`（详情可用 `/dashboard/plugins/:key`） |
| 菜单码 | `menu:plugin_management` |
| 查看 | `element:plugin_management:view` |
| 编辑 | `element:plugin_management:edit`（保存配置、启停、测连接） |

- 种子：`menu_seed` + MySQL/PG 迁移；管理员默认有，普通角色默认无
- 菜单位置：靠近「MCP 工具集」
- 不做用户模式 / Embed 入口
- 权限树与 `permission_service` 文案同步登记

## 4. 页面结构

### 4.1 列表

- 数据：**注册表元数据** × 库内设置合并（见 5.0：注册表需补 display_name / summary / capabilities）
- 卡片字段：名称、简介、状态（未配置 / 已停用 / 已启用 / 探测失败）、最近探测时间
- 进入详情；无「从市场安装」

### 4.2 详情（全页，三 Tab）

| Tab | 内容 |
| :--- | :--- |
| 配置 | OpenAPI 基址、`app_key`、`app_secret`、`corpid`；启停；保存；测试连接 |
| 能力 | 来自注册元数据的静态能力清单（认证 / 流程 / 文件 / 部门 / 人员及路径摘要，对齐部署说明） |
| 调用日志 | 见第 6 节 |

### 4.3 状态规则

- 缺必填 → **未配置**，不可开成「已启用」
- 开关开且必填齐 → **已启用**
- 开关关 → **已停用**
- 最近探测失败 → 黄标「探测失败」，**不强制**关闭启用
- 「已配置」判定：DB 必填齐；**仅 env 有值、DB 空** 时列表显示「可用环境变量（建议迁入配置）」——不算 UI「已启用」，业务运行时仍可按 5.3 兜底读 env（开发便利），生产以 UI 为准

## 5. 配置存储与 API

### 5.0 注册表扩展（实现前置）

当前 `runtime/registry` 只有 factory + 单活 key。列表/能力 Tab 需要最少元数据：

- `key` / `display_name` / `summary` / `capabilities[]`（模块、方法、路径摘要）
- `list_plugins()` 供 Portal 列表；本期仍单活 `ecology10`

### 5.1 表 `ai_plugin_settings`（每插件一行）

| 字段 | 说明 |
| :--- | :--- |
| `plugin_key` | PK，如 `ecology10` |
| `enabled` | 是否启用 |
| `base_url` | OpenAPI 基址（须以 `/papi/openapi` 结尾，无尾斜杠） |
| `app_key` | 应用标识 |
| `corpid` | 公司 ID |
| `app_secret_encrypted` | Fernet（`ENCRYPTION_KEY`）；读接口只回 `secret_configured: bool` |
| `last_probe_at` / `last_probe_ok` / `last_probe_message` | 最近探测 |
| `updated_at` / `updated_by` | 配置变更审计（操作人姓名或登录名） |

MySQL：`db-prod/V*.sql`；PostgreSQL：`db-prod-pg/V*.sql`。  
**优先级**：DB 已启用配置 > env 兜底（仅开发）。PUT 时 `app_secret` 空字符串 / 省略 = **保留原密文**，禁止误清空。

### 5.2 Portal API

| 方法 | 路径 | 权限 |
| :--- | :--- | :--- |
| GET | `/api/portal/plugins` | view |
| GET | `/api/portal/plugins/{key}` | view |
| PUT | `/api/portal/plugins/{key}` | edit |
| POST | `/api/portal/plugins/{key}/probe` | edit |
| GET | `/api/portal/plugins/{key}/calls` | view |

`GET .../calls` 查询参数：`status`、`sys_module`、时间起止、`page`、`page_size`（默认 20，上限 100）；响应带 `total`。  
索引：`(plugin_key, created_at DESC)`；可选 `(plugin_key, status, created_at)`。

### 5.3 测试连接与运行时

- 使用当前已存配置（或「校验写入前」的临时配置），走 ecology10 `AuthService` 换 token（authorize → access_token 或项目已有最短探活路径）
- 成败均写 `last_probe_*`；失败给人话，不甩堆栈
- **探测不写入** `ai_plugin_call_logs`（避免污染业务流水；探测结果只在 settings）
- 业务运行时仅使用「已启用且已配置」的 DB 设置；否则人话提示去插件管理启用（开发环境允许 env 兜底时在日志里标明来源）

本期：**全局一套 OA**，不做多租户多套配置。

## 6. 调用日志

### 6.1 埋点与上下文

`app/plugins/ecology10/http_transport` 的 `request_json` / `request_bytes` 统一写入。现状传输层**没有**模块/操作人参数，实现时必须补：

1. 各 Service / assemble / reject 调用处传入 **`sys_module`**（见 6.2 枚举）
2. **`operator_name`** 用 `contextvars` 从 Portal/业务入口注入；智能体或无登录上下文记 `系统`
3. `raise_for_status` 失败也要落库：`status=error`，`response_body` 尽量保留响应正文或错误摘要字符串
4. 写库失败不得打断主调用（吞掉日志异常并打应用日志）
5. 单字段正文硬顶（建议 **256 KiB**）：超出截断并在末尾标注 `…[truncated]`，防止大 JSON/异常响应撑爆表

### 6.2 表 `ai_plugin_call_logs`

| 展示名 | 字段 | 说明 |
| :--- | :--- | :--- |
| — | `id` | 主键 |
| — | `plugin_key` | 插件 |
| 功能模块 | `sys_module` | **细粒度枚举**，与部署说明路径一一对应，例如 `auth.authorize` / `auth.access_token` / `auth.refresh_token` / `flow.todo_list` / `flow.todo_count` / `flow.get_request` / `flow.get_request_log` / `flow.get_reject_nodes` / `flow.submit` / `flow.reject` / `file.download` / `dept.list` / `user.find` / `user.get` / `user.query_employee` |
| 请求报文 | `request_body` | 默认**原文**；见 6.3 密钥例外 |
| 返回报文 | `response_body` | 默认**原文**；`file.download` 只记元数据（file_id、bytes），不落二进制 |
| 操作人 | `operator_name` | 平台操作人姓名或登录名；无则 `系统` |
| 操作时间 | `created_at` | 调用时间 |
| 结果 | `status` | `success` / `error` |

**明确不做的列**：method、path、http_status、duration_ms、user_id、trace_id、error_summary、truncated 等（模块粒度已覆盖「调了哪类接口」）。

### 6.3 安全、密钥例外与保留

- 业务单据报文：**不脱敏**，仅持有 `plugin_management` 权限者可看
- **唯一例外**：`auth.access_token` 请求里的 `app_secret`、`auth.refresh_token` 请求里的 `refresh_token` 落库前替换为 `***`（否则 view 权限等于拿到应用密钥；与「业务原文」目标不冲突）
- 响应里的 `access_token` / `refresh_token` 同样替换为 `***`
- 默认保留 **30 天**：复用或对齐现有审计保留任务风格，增加按 `created_at` 删除的清理；实现时在迁移或运维说明中写清入口
- 文件下载不落整段二进制正文

### 6.4 UI

调用日志 Tab：表格列 = 功能模块、结果、操作人、操作时间；请求/返回在行内摘要 + 点击侧抽屉看全文。筛选：结果、模块、时间。分页与 API 一致。

## 7. 非目标

- 插件市场上架 / 上传包 / 卸载
- 多套 OA 租户
- 用户模式与 Embed 入口
- 调用日志大盘图表
- 把密钥同步进智能体版本配置
- 探测记录进业务调用流水

## 8. 验收标准

1. 侧栏「智能体开发平台」下有「插件管理」，无权限不可见  
2. 列表可见 ecology10；详情含配置 / 能力 / 调用日志  
3. 可保存基址、`app_key`、`app_secret`、`corpid`；密钥保存后不回显明文；空 secret 更新不抹掉旧值；可启停  
4. 「测试连接」有成败反馈并更新探测状态；**不**产生调用日志行  
5. 业务调用后日志可见：功能模块、请求/返回报文、操作人、操作时间、结果；认证换票密钥位为 `***`，其它业务原文  
6. 未启用时业务侧提示前往插件管理启用  
7. 调用日志分页与按结果/时间筛选可用  

## 9. 测试约定（实现时）

- 后端：settings CRUD（含 secret 保留）、probe 不写 calls、transport 成功/HTTP 失败写日志、密钥例外、权限、分页；`tests/` 补测并更新 `tests/CHECKLIST.md`  
- 前端：路由 / 菜单码 / Tab / 分页筛选契约（`--confcutdir=tests/frontend`）  
- 迁移：MySQL 与 PG 成对新增，不改旧脚本  

## 10. 实现顺序建议

1. 注册表元数据 + 迁移 + 模型 + Portal API  
2. transport 上下文 / sys_module / 写日志（含错误路径与密钥例外）  
3. 菜单种子 + 前端全页列表/详情  
4. 保留清理挂钩  
5. 契约与定向 pytest；实机启停与一笔业务调用验日志  

## 11. 自检修订摘要（相对初稿）

| 问题 | 处理 |
| :--- | :--- |
| 对齐 MCP 却用整页抽屉 | 改为独立全页；仅日志行用侧抽屉 |
| registry 无列表/能力元数据 | 增加 5.0 扩展 |
| transport 无模块/操作人 | 强制 sys_module + contextvars |
| HTTP 失败不落库 | 错误路径也写 `status=error` |
| 换票会把 `app_secret` 原文进日志 | 认证 token 字段落库前 `***` |
| 探测污染业务流水 | 探测只写 settings |
| calls 无分页/索引 | 补分页参数与索引 |
| 超大报文撑库 | 256 KiB 截断 |
| env 与 UI「已配置」含糊 | 明确优先级与展示文案 |
| PUT 空 secret 易误清空 | 省略/空 = 保留 |
| 无配置变更人 | `updated_at` / `updated_by` |
| 模块过粗无法区分接口 | 细粒度 `sys_module` 枚举对齐部署表 |
| 30 天清理只是建议 | 纳入实现顺序与验收周边 |
