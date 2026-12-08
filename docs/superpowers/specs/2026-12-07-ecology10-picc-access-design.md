# Ecology10 picc 访问门（接入期）

## 目标

picc **只带集成 Key** 调 nanzi；**不接触** E10 `appKey` / `secret` / `accessToken`。nanzi 用插件管理里已启用的 `ecology10` 配置代持凭证并换 token。

只读访问门：status、流程详情、待办列表。退回 / 同意写回后续再加。

## 鉴权

- 头：`X-API-Key: <PICC_INTEGRATION_API_KEY>`
- 依赖：`app.api.portal.deps_integration.require_picc_integration`
- 拒绝 portal / embed 会话 cookie 冒充
- 未配置集成 Key → 503

## 接口

前缀：`/api/portal/integration/ecology10`

### `GET /status`

| 字段 | 说明 |
| :--- | :--- |
| `configured` / `enabled` / `status` | 插件配置态 |
| `config_source` | `db` / `env` / null |
| `default_userid_configured` | 是否有默认操作人 |
| `base_url` | 基址（无 secret） |
| `token_ok` / `token_message` | 可选探测换 token（`probe_token`，默认 true） |

### `GET /workflows/{request_id}`

- Query：`userid` 可选，覆盖插件 `default_userid`
- nanzi：换 token → `fetch_workflow_business_detail` → 返回 `{ request_id, userid, detail }`
- `detail` 为组装后的 Portal 近似形态（`errno` / `field_values` / `approval_values` 等）

### `GET /todos`

- Query：`userid` 可选；`page_size`（默认 100）；`max_pages`（默认 50）
- nanzi：换 token → 按操作人分页拉 `getToDoWorkflowRequestList` → `{ userid, items, count }`
- `items[]` 保留上游字段，并补 `requestId` / `workflowId` / `requestName` / `workflowName` / `receiveTime` 别名供 picc 映射
- 不回 E10 secret / accessToken

## 默认操作人

- 表字段：`ai_plugin_settings.default_userid`（迁移 PG `V163` / MySQL `V263`）
- 环境回退：`ECOLOGY10_DEFAULT_USERID`
- 请求显式 `userid` > 库配置 > 环境变量；都没有 → 400

## 不做

- 薄 SDK 全量透传
- 把 `/api/portal/plugins*` 管理页放开给集成 Key
- 同意 / 驳回写回（后续）
