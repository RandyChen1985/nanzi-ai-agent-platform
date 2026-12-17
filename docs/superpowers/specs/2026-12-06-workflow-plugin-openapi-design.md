# 流程插件 · 泛微 E10 OpenAPI（Java SDK 同构移植）

| 项 | 内容 |
| --- | --- |
| 状态 | **实现中（接口层已落地）** |
| 日期 | 2026-12-06 |
| 来源 SDK | `weaver-openapi-sdk-10.0.2409.01`（桌面 TEMP 解包） |
| 读者 | 实现插件接口的同学；智能审批切流不在本期 |

---

## 0. 一句话

在平台内建立可插拔的流程对接能力：极薄 **runtime 插座** + **ecology10 插件**。本期只交付插件侧接口与实现骨架——**ecology10 内类名、方法名、入参/出参类型名、HTTP 路径与 Java SDK 保持一致**；用 Python（httpx）按同样契约调用官方 OpenAPI。不做管理 UI、不做智能审批整链切流、不整包搬运 jar 里无关业务（CRM/考勤等）。

---

## 1. 意图与成功标准

### 1.1 为什么做

- 智能审批及后续能力需要稳定的流程读写能力（授权、待办、详情、附件、意见、提交、退回）。
- 官方能力以 Java OpenAPI SDK 为准；现有 Pulsar Portal 客户端与官方路径不一致，不宜再作为 E10 主路径。
- 后续可能换其它流程系统：平台侧用插件插座；**仅 E10 这一个插件**要求与 Java SDK 同构，方便对照文档与联调。

### 1.2 成功标准

1. 调用方可在 `app/plugins/ecology10` 下找到与 Java 同名的 `AuthService` / `FlowService` / `FileService` 及本期用到的 pojo。
2. 每个已移植方法：同名、同类参数顺序语义、同一相对 URL、同一请求体/表单字段名；用 mock HTTP 契约测试锁住。
3. runtime 能注册并解析当前唯一 active 插件（本期可默认 `ecology10`，配置/DB 管理面可后置）。
4. 未移植的 SDK 方法不出现半吊子占位；需要时再按同构规则追加。

### 1.3 非目标 / 反目标

| 不做 | 原因 |
| --- | --- |
| 管理台启停 UI、任意 wheel 热加载 | 本期只写接口 |
| 智能审批 / Agent 工具整链切到本插件 | 后置；避免与接口交付搅在一起 |
| 删除或改写现有 `app/services/approval/weaver` | 过渡期保留；切流另开任务 |
| 移植 CRM / 考勤 / 日程 / 云桥等无关 Service | YAGNI |
| 在 ecology10 内发明 `list_todos` 等域名 | 与「和 Java 一样」冲突 |
| 伪造成功响应 | 与现有 weaver 纪律一致 |

---

## 2. 约束

- 运行时 Python 3.11；异步优先（`httpx.AsyncClient`），类名仍保持 Java 风格 PascalCase。
- 密钥：`app_key` / `app_secret` 等只来自环境变量或后续配置存储，不入库明文到日志。
- 鉴权用法与 SDK 一致：**应用级 `access_token` + 每次业务调用带 `userid`**。
- 单据权威在 E10；本插件只做 HTTP 客户端同构层。

---

## 3. 方案比选（已选）

| 方案 | 要点 | 结论 |
| --- | --- | --- |
| 1. 领域 Facade + Provider 抽象名 | 审批好用，但插件表面不像 SDK | 不作为插件表面 |
| 2. 审批包内继续扩 Protocol | 最快，不可插拔 | 否 |
| 3. 插件运行时 + E10 同构插件 | 插座可换系统；E10 与 Java 一致 | **已选（务实版）** |

务实版含义：可装多个插件、同时只活一个；切换 = 配置/登记变更 + 清缓存；**不**做运行时动态装未知代码。本期甚至可以先写死 active=`ecology10`，登记表后补。

OpenAPI vs Pulsar：ecology10 **以 OpenAPI SDK 为准（选项 A）**。

---

## 4. 目录与职责

本期**不设** `workflow` 领域父包：仅 `app/plugins/runtime`（插座）+ `app/plugins/ecology10`（厂商实现）。

```text
app/plugins/
  runtime/                      # 插座（不是 Java 同构层）
    __init__.py
    registry.py                 # 注册 / 解析当前 active 插件
    facade.py                   # 可选：返回 active 插件实例
    errors.py
  ecology10/                    # ★ 与 Java SDK 同构的唯一范围
    __init__.py                 # 导出 AuthService / FlowService / FileService
    service/
      AuthService.py
      FlowService.py
      FileService.py
    pojo/
      auth/params/…             # AccessTokenParam, CodeParam, …
      auth/res/…                # AccessToken, Code, …
      flow/params/…             # FlowVo, …
      flow/params/vo/…          # 仅本期方法依赖到的类型
      flow/res/…                # *ResultVo
      flow/res/vo/…
      file/params/…
      file/res/…
      ApiResult.py / MessageResult.py  # 若被引用则同构引入
    util/
      HostUtil.py               # beforeRequestCheckHeaders
    http_transport.py           # 内部：httpx 封装（Java 无此类名，允许存在）
    plugin.py                   # runtime 注册钩子（平台用，非 SDK 表面）
```

**命名规则（仅 ecology10）**

| 规则 | 说明 |
| --- | --- |
| 类名 | 与 Java 完全一致（`AuthService`、`FlowVo`、`FlowListResultVo`…） |
| 方法名 | 与 Java 完全一致（含 `V1`/`V2`/`V3` 后缀） |
| 字段名 | JSON/表单字段与 SDK 一致；Python 属性可用与 Java bean 相同的 camelCase（Pydantic `populate_by_name`）或提供同名别名，**序列化出去的 key 必须与 Java 一致** |
| 包路径 | 逻辑对齐 `com.weaver.openapi.*`；物理路径在 `ecology10/` 下按 `service` / `pojo` / `util` 展开 |
| 文件名 | 允许与类同名的 `AuthService.py`（为对照 SDK）；若与仓库惯例冲突，实现计划里统一，但 **import 名仍是类名** |

**runtime 不要求** Java 同名；禁止把 E10 专有类型泄漏进其它插件契约（其它插件将来自建表面）。

---

## 5. 本期接口契约（写清 · 可对照实现）

以下全部来自 SDK `10.0.2409.01` 源码对照。Python 侧：**类名/方法名/请求字段名/路径/Content-Type 一致**；实现推荐 `async`，签名形状不变。

公共约定：

- 每个方法形参均为 `(vo|param, host: str, headers: dict[str, str] | None)`。
- 调用前执行 `HostUtil.beforeRequestCheckHeaders(host, headers, contentType)`（去尾 `/`，写入 `Content-Type`）。
- `host` 为 OpenAPI 根地址（无尾斜杠），路径为相对 path。
- 失败：HTTP 非 2xx 或业务 `errcode`/`message` 表示失败时抛错，禁止伪造成功。
- 嵌套返回类型字段与 Java pojo 同名；下表列「返回」为顶层类型，实现时按 SDK 展开用到的子字段。

---

### 5.1 `AuthService`

#### 5.1.1 `getAuthAccessToken`

```text
AccessToken getAuthAccessToken(AccessTokenParam tokenParam, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/oauth2/access_token` |
| Content-Type | `application/x-www-form-urlencoded` |
| 传参方式 | **form** |

| form 字段 | 来自 |
| --- | --- |
| `app_key` | `tokenParam.appKey` |
| `app_secret` | `tokenParam.appSecret` |
| `grant_type` | `tokenParam.grantType` |
| `code` | `tokenParam.code` |

**返回 `AccessToken`**（继承 `NormalResult`：`errcode`/`errmsg`/`code`/`msg`）另含：`accessToken`、`acessToken`（SDK 拼写）、`refreshToken`、`expiresIn`。

#### 5.1.2 `refreshAccessToken`

```text
AccessToken refreshAccessToken(AccessTokenParam tokenParam, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/oauth2/refresh_token` |
| Content-Type | `application/json` |
| 传参方式 | **JSON body** |

| JSON 字段 | 来自 |
| --- | --- |
| `grant_type` | `tokenParam.grantType` |
| `refresh_token` | `tokenParam.refreshToken` |

**返回**：同 `AccessToken`。

#### 5.1.3 `getAuthCode`（本期纳入，与 SDK 完整 AuthService 对齐）

```text
Code getAuthCode(CodeParam code, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `GET {host}/oauth2/authorize` |
| Content-Type | `application/x-www-form-urlencoded` |
| 传参方式 | **form/query**（SDK 使用 `.form`） |

| 字段 | 来自 |
| --- | --- |
| `corpid` | `code.corpId` |
| `response_type` | `code.responseType` |
| `state` | `code.state` |

**返回**：`Code`。

---

### 5.2 `FlowService`（列表 / 详情 / 提交退回等方法）

> 列表口径（与 Java SDK / 实机一致）：`getToDo*` = 待办；`getHandled*` = 已办（**含未归档**）；`getProcessed*` = **已归档**已办。入参字段三者相同。

#### 5.2.1 `getToDoWorkflowRequestListV1` — 待办列表

```text
FlowListResultVo getToDoWorkflowRequestListV1(FlowVo flowVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/api/workflow/list/paService/v1/getToDoWorkflowRequestList` |
| Content-Type | `application/json` |
| 传参方式 | **JSON body** |

| JSON 字段 | 来自 `FlowVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `pageNo` | `pageNo` |
| `pageSize` | `pageSize` |
| `condition` | `condition` |

**返回 `FlowListResultVo`**：`message: NormalResult` + `data: List[FlowList]`。  
`FlowList` 关键字段（同构即可，完整字段按 Java）：`requestid`、`requestname`、`flowStatus`、`creatorId`、`creatorName`、`createTime`、`receiveTime`、`lastOperatorId` 等。

#### 5.2.2 `getToDoWorkflowRequestCountV1` — 待办数量

```text
FlowResultVo getToDoWorkflowRequestCountV1(FlowVo flowVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/api/workflow/list/paService/v1/getToDoWorkflowRequestCount` |
| Content-Type | `application/json` |
| 传参方式 | **JSON body** |

| JSON 字段 | 来自 `FlowVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `pageNo` | `pageNo` |
| `pageSize` | `pageSize` |
| `condition` | `condition` |

**返回 `FlowResultVo`**（`MessageResult` 子类，含 count/列表类 data 字段，按 Java `FlowResultVo` 同构）。

#### 5.2.2a `getHandledWorkflowRequestListV1` / `Count` — 已办（含未归档）

与待办同构：`POST …/getHandledWorkflowRequestList`、`…/getHandledWorkflowRequestCount`；JSON body 字段同 §5.2.1（`access_token` / `userid` / `pageNo` / `pageSize` / `condition`）。返回分别为 `FlowListResultVo`、`FlowResultVo`。

#### 5.2.2b `getProcessedWorkflowRequestListV1` / `Count` — 已归档已办

与待办同构：`POST …/getProcessedWorkflowRequestList`、`…/getProcessedWorkflowRequestCount`；JSON body 字段同 §5.2.1。返回分别为 `FlowListResultVo`、`FlowResultVo`。

#### 5.2.2c `getBaseInfoByCondition` — 按条件查工作流基础信息（含流程名称）

OpenDoc pathdef，非 Java `FlowService` 表面方法。

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/api/workflow/pathdef/openapi/getBaseInfoByCondition` |
| Content-Type | `application/json` |
| 传参方式 | **JSON body** |

| JSON 字段 | 来自 `FlowVo` | 说明 |
| --- | --- | --- |
| `access_token` | `accessToken` | 必填 |
| `userid` | `userid` | 必填 |
| `workflowType` | `workflowType` | 可选；类型 id，`-1` 为「其它」 |
| `workflowName` | `workflowName` | 可选；按名称过滤 |
| `status` | `status` | `1` 启用 / `2` 历史版本 / `5` 停用 / `9` 模板；封装默认传 `1`（只查启用） |

不传其它过滤条件时返回当前用户可见的启用工作流。返回 `BaseInfoByConditionResultVo`：`message` + `baseInfoList`。封装后每项只保留关键字段：`id`、`workflowName`、`workflowDesc`、`workflowType`、`workflowTypeName`、`status`。`workflowTypeName` 由 `classifyFlowV2`（`GET {host}/workflow/v2/classify`，返回 `formCategories[].id/name`）按类型 id 补齐；目录失败时名称留空，不阻断列表。

#### 5.2.3 `getWorkflowRequestV1` — 流程详情

```text
WorkFlowRequestInfoResultVo getWorkflowRequestV1(FlowVo flowVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `GET {host}/api/workflow/core/paService/v1/getWorkflowRequest` |
| Content-Type | `application/x-www-form-urlencoded` |
| 传参方式 | **form** |

| form 字段 | 来自 `FlowVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `requestId` | `requestId` |

**返回 `WorkFlowRequestInfoResultVo`**：`message` + `data: WorkFlowRequestInfo`。  
`WorkFlowRequestInfo`：`workflowBaseInfo`、`workflowRequestLogs`、`formData`、`status`。  
附件 fileId 从 `formData`（及日志若有）解析，**不另造 Flow 方法**。

#### 5.2.4 `getRequestLogV1` — 审批意见

```text
FlowSignResultVo getRequestLogV1(FlowVo flowVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `GET {host}/api/workflow/core/paService/v1/getRequestLog` |
| Content-Type | `application/x-www-form-urlencoded` |
| 传参方式 | **form** |

| form 字段 | 来自 `FlowVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `requestId` | `requestId` |
| `otherParams` | `otherParams` |

**返回 `FlowSignResultVo`**：`message` + `data: List[FlowSign]`。  
`FlowSign` 关键字段：`id`、`content`、`originContent`、`addTime`、`stepName`、`nodeId`、`commentor`、`commentType`、`workflowId` 等。

#### 5.2.5 `submitRequestV1` — 提交 / 同意

```text
FlowRequestResultVo submitRequestV1(FlowVo flowVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/api/workflow/core/paService/v1/submitRequest` |
| Content-Type | `application/json` |
| 传参方式 | **JSON body** |

| JSON 字段 | 来自 `FlowVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `requestId` | `requestId` |
| `remark` | `remark` |
| `formData` | `formData` |
| `otherParams` | `otherParams` |

**返回 `FlowRequestResultVo`**：`message: FlowMessage`。

#### 5.2.6 `rejectRequestV1` — 退回

```text
FlowRequestResultVo rejectRequestV1(FlowVo flowVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/api/workflow/core/paService/v1/rejectRequest` |
| Content-Type | `application/json` |
| 传参方式 | **JSON body** |

| JSON 字段 | 来自 `FlowVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `requestId` | `requestId` |
| `remark` | `remark` |
| `otherParams` | `otherParams` |

**返回 `FlowRequestResultVo`**。退到指定节点等扩展放在 `otherParams`（与 SDK 一致），本期不发明新字段名。

---

### 5.3 `FileService`

#### 5.3.1 `downloadFileV2` — 附件下载

```text
InputStream downloadFileV2(FileVo fileVo, String host, Map<String,String> headers)
```

Python 返回类型：`bytes` 或异步字节流（实现计划选定），语义对齐 Java `InputStream`。

| 项 | 值 |
| --- | --- |
| HTTP | `GET {host}/api/file/v2/common/download/{fileId}` |
| Content-Type | `application/x-www-form-urlencoded` |
| 传参方式 | **form**；`fileId` 在 **path** |

| form 字段 | 来自 `FileVo` |
| --- | --- |
| `access_token` | `accessToken` |
| `userid` | `userid` |
| `module` | `module` |

| path | 来自 |
| --- | --- |
| `fileId` | `fileVo.fileId` |

#### 5.3.2 `queryFileInfo`（可选，联调需要时同构纳入）

```text
FileResultVo queryFileInfo(FileVo fileVo, String host, Map<String,String> headers)
```

| 项 | 值 |
| --- | --- |
| HTTP | `POST {host}/api/file/v2/common/file/queryFileInfo` |
| Content-Type | `application/json`（headers 预处理）；SDK 实际用 `.form(paramMap)` |
| 传参方式 | 与 Java 一致：`access_token`、`userid`、`fileIdList`、`module`、`tenantKey`、`queryAll`、`pageNo`、`pageSize`、`auth` |

一期若详情已含文件名/大小，可暂缓；一旦纳入必须同名同字段。

---

### 5.4 本期必建 pojo 清单（按引用）

| 类型 | 用途 |
| --- | --- |
| `AccessTokenParam`、`CodeParam` | Auth 入参 |
| `AccessToken`、`Code`、`NormalResult` | Auth 出参 |
| `FlowVo` | Flow 入参（至少含上表用到的属性；其余可选） |
| `FlowListResultVo`、`FlowList` | 待办列表 |
| `FlowResultVo` | 待办 count 等 |
| `WorkFlowRequestInfoResultVo`、`WorkFlowRequestInfo`、`WorkflowBaseInfo`、`WorkFlowRequestFromData`、`WorkFlowRequestLog` | 详情 |
| `FlowSignResultVo`、`FlowSign`、`FlowCommentor` | 意见 |
| `FlowRequestResultVo`、`FlowMessage` | 提交/退回 |
| `FileVo`、`FileResultVo`（若用 queryFileInfo） | 附件 |
| `MessageResult` | 多数 Result 基类 |
| `HostUtil` | 工具 |

`FlowVo` / 详情子结构字段很多：实现时 **从 Java 源拷贝本期方法碰到的字段**；未碰到的可不建或建为 Optional，禁止改名。

---

### 5.5 明确不在本期的方法

`createFlowV2/V3`、`doCreateRequestV1`、`doIntervenorV1`、`doForceOverV1`、`approveFlowV2/V3`、监控统计、CRM/考勤等——不建空壳。

---

## 6. 能力对照（业务语言 → 上表接口）

| 业务能力 | 调用 |
| --- | --- |
| 授权 | `AuthService.getAuthAccessToken`（+ 必要时 `getAuthCode` / `refreshAccessToken`） |
| 获取待办 | `FlowService.getToDoWorkflowRequestListV1`（+ `getToDoWorkflowRequestCountV1`） |
| 获取已办（含未归档） | `FlowService.getHandledWorkflowRequestListV1`（+ `getHandledWorkflowRequestCountV1`） |
| 获取已归档已办 | `FlowService.getProcessedWorkflowRequestListV1`（+ `getProcessedWorkflowRequestCountV1`） |
| 获取全部流程名称 | `FlowService.getBaseInfoByCondition`（`status` 默认 `1` 启用；其它过滤可不传） |
| 流程详情 | `FlowService.getWorkflowRequestV1` |
| 审批意见 | `FlowService.getRequestLogV1` |
| 流程附件 | 详情解析 fileId → `FileService.downloadFileV2` |
| 提交流程 | `FlowService.submitRequestV1` |
| 退回流程 | `FlowService.rejectRequestV1` |

---

## 7. 鉴权用法（与 SDK 一致）

1. 使用配置中的 `app_key` / `app_secret`（及必要的 `code` / `grant_type`）调用 `getAuthAccessToken`。
2. 缓存 `access_token`（及 refresh）；过期走 `refreshAccessToken`。
3. 业务方法由调用方设置 `FlowVo.accessToken`、`FlowVo.userid`（或 FileVo 同等字段）——与 Java 示例相同。
4. 本期不做完整「平台用户 → E10 userid」产品化映射；调用方显式传 `userid`。映射可后置。

---

## 8. runtime 插座（极薄）

本期最小行为：

- `register_plugin(key, factory)`；启动时 ecology10 自注册 `key="ecology10"`。
- `get_active_plugin()` → 当前插件模块/服务入口（可先常量 active）。
- 不在本期强制领域级 `list_todos` Facade；审批切流任务再决定是否加「领域适配层」（适配层在 runtime 或 approval 内，**不得改 ecology10 类名**）。

---

## 9. 配置

环境变量建议（名称实现时可落入 `env.example`）：

| 变量 | 含义 |
| --- | --- |
| `WEAVER_OPENAPI_HOST` | 如 `https://api.eteams.cn` 或私有化网关 |
| `WEAVER_OPENAPI_APP_KEY` | 对应 SDK `app_key` |
| `WEAVER_OPENAPI_APP_SECRET` | 对应 SDK `app_secret` |
| `WEAVER_OPENAPI_PLUGIN_KEY` | 默认 `ecology10`（单活） |

不与现有 `KSYUN_OA_*` Pulsar 变量混用，避免两套鉴权缠在一起。

---

## 10. 错误处理

| 情况 | 行为 |
| --- | --- |
| 网络/HTTP 非 2xx | 抛错，日志脱敏（token 红acted） |
| 业务 JSON 表示失败 | 抛错，保留原始 errno/message 字段名（若有） |
| 缺少必填配置 | 启动或首次调用时显式失败 |
| 未移植方法被调用 | 不存在该方法（AttributeError）或明确 `NotImplementedError`——禁止空成功 |

---

## 11. 测试策略

| 层 | 要求 | 标记 |
| --- | --- | --- |
| HostUtil / 序列化字段名 | 单测 | `no_infrastructure` |
| Auth/Flow/File 各方法 | httpx mock：断言 URL、method、form/json 关键字段与 SDK 一致 | `no_infrastructure` |
| 注册表 active 解析 | 单测 | `no_infrastructure` |
| 不连真实 E10 | 本期默认 | — |

交付时更新 `tests/CHECKLIST.md`；命令与 passed 数写入 PR/汇报。

变异验证建议：故意改错一个 path 或字段名，对应契约测试应变红。

---

## 12. 与现有代码关系

| 现有 | 本期 |
| --- | --- |
| `app/services/approval/weaver/*` | 不动；仍服务当前审批 |
| `get_weaver_workflow_detail` | 不动；切流另开 |
| 新插件 | 并行存在，供联调与后续切换 |

---

## 13. 实现时对照源

以解包目录为准：

`C:\Users\Administrator\Desktop\TEMP\weaver-openapi-sdk-10.0.2409.01\com\weaver\openapi\`

实现每一方法前通读对应 Java 方法体（参数 map、HTTP 动词、Content-Type），禁止只抄方法名。

建议将 SDK 解包或所需 Java 源纳入仓库只读参考目录（可选，如 `third_party/weaver-openapi-sdk-10.0.2409.01-ref/`），避免桌面路径丢失；**不**把整 jar 当运行依赖。

---

## 14. 分期

| 阶段 | 内容 |
| --- | --- |
| **本期** | runtime 极薄注册 + ecology10 同构接口（§5 清单）+ 契约测试 |
| 下期 | 平台 userid 映射、审批/工具切 facade、Pulsar 废弃路径 |
| 更后 | DB 插件登记/管理 UI、第二家流程插件 |

---

## 15. 业务详情组装层（非 Java SDK 表面）

审批侧习惯的 Portal 形态是 `{errno:10000, data:{field_values, approval_values, …}}`，与 OpenAPI `getWorkflowRequest` / `getRequestLog` 原始 JSON 不同。

**决议（选项 2）**：在 `ecology10/assemble.py` 提供组装方法，**不**新增 OpenAPI HTTP 方法、**不**改 Java 同构 Service 表面。

| 入口 | 作用 |
| --- | --- |
| `assemble_workflow_business_detail(detail, logs)` | 纯函数：OpenAPI 详情 + 意见 → Portal 近似报文 |
| `fetch_workflow_business_detail(flowVo, host, headers)` | 调 `getWorkflowRequestV1` + `getRequestLogV1` 后组装 |

映射要点：`formData.dataDetails` → 中文键 `field_values`（明细表按 subForm 名聚成 list[dict]）；`getRequestLog` → `approval_values`（操作类型/时间/意见/人员/节点/附件）。

---

## 16. 实现时可自行决定（不改变产品形状）

- Pydantic v2 vs dataclass（只要序列化 key 与 Java 一致）。
- `async` 客户端生命周期（每调用新建 vs 共享）。
- 文件名 `AuthService.py` vs `auth_service.py`（类名不变）。

---

## 17. 规格自检

- [x] 无 TBD 占位；本期范围与后置已切开  
- [x] ecology10 同构 vs runtime 插座职责无矛盾  
- [x] 单活 + OpenAPI 鉴权与「只写接口」一致  
- [x] 附件路径不发明非 SDK 方法名  
- [x] 测试与 CHECKLIST 要求已写  
- [x] 业务详情组装层与 SDK 同构层边界清楚  

---

## 18. 审批记录

| 决议 | 选择 |
| --- | --- |
| 形态 | 插件（方案 3 务实版） |
| 活跃模式 | 当前单活 |
| E10 传输 | 官方 OpenAPI（非 Pulsar） |
| 本期范围 | 只写插件接口（§5） |
| 命名 | **仅 ecology10 与 Java 全同构** |
| 鉴权 | 与 SDK 一致：应用 token + userid |
| 业务详情形态 | 插件内组装（选项 2），非新 OpenAPI 方法 |
