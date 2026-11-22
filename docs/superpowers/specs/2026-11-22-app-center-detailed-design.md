# 应用中心详细设计文档

| 项 | 内容 |
| --- | --- |
| 状态 | **详细设计稿**（2026-11-22） |
| 作者 | 架构评审 |
| 范围 | 应用中心完整架构：接入模型、能力绑定、目录管理、通道、权限、前端、数据库、API、验收标准 |
| 前置 | 请先读 `2026-11-20-app-center-mozi-design.md`（总体 ADR）和 `2026-11-22-app-center-redesign.md`（已知问题清单） |
| 交付形式 | 本文作为开发执行依据；最终由架构师按 §12 验收标准验收 |

---

## 0. 核心定位（不可偏离）

```
平台（Mozi）= AI 能力底座
  │  身份、Agent、MCP、事件、任务通知、权限
  │  这里沉淀公共能力，质量由平台保证
  │
  └── App = 日抛业务壳
        任何形态（手机 App、PC 页面、第三方系统、小程序……）
        通过平台 API 调用底座能力
        壳随时可换，底座能力和数据不随壳消失
```

**一句话**：Mozi 是水，App 是容器。容器可以扔，水留着。

**对开发的直接含义**：
- 应用中心不是"页面列表"，是**App 的注册与能力接入管控中心**
- App 研发不需要搭自己的 Agent 运行时，只需要调平台 API
- App 形态不限：站内 Vue 页面、外链、手机端、第三方系统均可注册
- 换壳（改入口/改绑定）不影响历史执行记录、审计、权限关系

---

## 1. 整体架构分层

```
┌─────────────────────────────────────────────────────────┐
│  用户层（任意终端）                                        │
│  PC 页面 / 手机 App / 第三方系统 / 小程序 / CLI            │
└───────────────────────────┬─────────────────────────────┘
                            │  HTTP API（统一入口）
┌───────────────────────────▼─────────────────────────────┐
│  应用中心（管控层）                                        │
│  App 注册 / 目录 / 能力绑定声明 / 生命周期 / 权限           │
│  ┌─────────────┐ ┌──────────────┐ ┌──────────────────┐  │
│  │  catalog    │ │   runtime    │ │   invoke/gate    │  │
│  │  登记/目录  │ │  停用/启用   │ │  门禁/执行/审计  │  │
│  └─────────────┘ └──────────────┘ └──────────────────┘  │
└───────────────────────────┬─────────────────────────────┘
                            │  服务内调用
┌───────────────────────────▼─────────────────────────────┐
│  Mozi 能力底座                                            │
│  Agent 执行  │  MCP 工具  │  事件通道  │  任务通知         │
│  身份权限    │  会话管理  │  数据访问  │  执行记录          │
└─────────────────────────────────────────────────────────┘
```

**各层职责边界（硬性约束，不可混淆）**：

| 层 | 做什么 | 绝对不做什么 |
| --- | --- | --- |
| **App（壳）** | 业务 UI、业务流程入口、调平台 API | 自建 Agent 运行时、自建账号体系、直连数据库绕过平台 |
| **应用中心（管控层）** | App 注册登记、能力绑定声明、目录发现、生命周期、门禁 | 承载具体业务逻辑、替代业务权威数据源 |
| **Mozi 底座** | Agent/MCP/事件/通知等公共能力 | 耦合某个具体 App 的业务规则 |

---

## 2. App 接入模型

### 2.1 App 是什么

一个 App 在平台上是一条**注册记录**，不是一段代码。注册记录包含：

| 字段 | 含义 | 谁维护 |
| --- | --- | --- |
| `app_id` | 全局唯一稳定标识（如 `expense`、`approval`） | 研发定义，不可改 |
| `name` | 展示名称 | 管理员可改 |
| `path` / `external_url` | 入口地址（站内路径或外链 URL） | 研发定义，管理员可改绑定 |
| `app_type` | 接入形态（见 §2.2） | 研发定义 |
| `listing_status` | 目录发现态：`draft / published / unpublished` | 管理员控制 |
| `runtime_enabled` | 运行开关：`true/false`，服务端强制 | 管理员控制 |
| `bound_agent_id` | 通道②绑定的已发布 Agent | 管理员绑定 |
| `bound_event_topics` | 通道①订阅的事件主题列表 | 管理员配置（Phase 2） |
| `permissions_required` | 打开此 App 需要的权限码列表 | 研发声明，管理员可覆盖 |
| `description / category / icon` | 目录展示信息 | 研发给默认值，管理员可改 |

**核心约束**：
- `app_id` 一旦上线不可修改（会破坏执行记录关联、权限配置、事件订阅）
- 换壳 = 修改 `path/external_url/bound_agent_id`，`app_id` 不变
- `listing_status=unpublished`（目录下架）≠ `runtime_enabled=false`（运行停用），两者独立

### 2.2 App 接入形态

| 形态 | `app_type` | 入口方式 | 认证方式 | 本期支持 |
| --- | --- | --- | --- | --- |
| 站内页面 | `internal` | Vue 路由 `/dashboard/apps/{slug}` | 共享平台登录 Cookie | ✅ 已有 |
| 外链页面 | `external` | 跳转外部 URL（带 ticket） | ticket 换票（见 §2.3） | Phase 2 |
| 手机/客户端 | `native` | 移动端 / 桌面客户端 | Bearer Token | Phase 2 |
| 第三方系统 | `api_only` | 无页面，纯 API 调用 | API Key / Bearer Token | Phase 2 |
| 纯事件型 | `event_only` | 无页面，只订阅事件 | 事件执行身份 | Phase 2 |

**本期（Phase 1）**：只做 `internal`（站内页面），其余形态的注册记录可以提前建好，但接入验证推后。

**外链身份交接（Phase 2 设计方向）**：
```
用户点击外链 App
  → 应用中心生成一次性 ticket（包含 user_id、app_id、有效期 60s）
  → 跳转 external_url?ticket=xxx
  → 外链系统用 ticket 换 access_token
  → 外链系统携带 token 调平台 API
```

### 2.3 App 注册流程（研发 + 管理员协作）

```
研发侧（发版）：                    管理员侧（无需发版）：
  1. 在代码中定义默认种子              4. 在管理台上架（listing=published）
     （app_id / name / path / type）   5. 绑定已发布 Agent
  2. 写 DB 迁移 SQL 插入记录           6. 配置权限码
  3. 写前端路由（站内型）              7. 控制运行开关
                                       8. 随时下架/换绑定/停用
```

**日抛换壳操作清单**（管理员无需研发介入的部分）：
- 换绑定 Agent：`PATCH /apps/{app_id}/binding`
- 下架旧壳：`PATCH /apps/{app_id}/listing` → `unpublished`
- 停用运行：`PATCH /apps/{app_id}/runtime` → `false`
- 上架新壳：发版后修改 `path`，再把 `listing_status` 改回 `published`

---

## 3. 能力绑定契约

App 通过**声明绑定**告知平台"我需要哪些底座能力"，平台负责能力质量和执行安全。

### 3.1 通道②（主动调用）

```
App 前端 / 客户端
  → POST /api/portal/app-center/apps/{app_id}/invoke
      （可携带可选 agent_id 指定调用目标）
  → 平台门禁（身份 + 运行状态 + 权限 + bound_agent_id 存在性校验）
  → 路由：优先用请求中指定的 agent_id，回退到 bound_agent_id
  → Agent 执行
  → 返回 { content, execution_id, conversation_id }
```

**关键约束**：
- App 不直接调 Agent API，必须经过 `/invoke` 门禁
- `bound_agent_id` 是**门禁锚点**：管理员在管理台配置，代表"此 App 有能力绑定声明"；门禁要求 `bound_agent_id` 非空才放行
- 单个 App 可以包含多个能力点（例如"月度分析"和"异常检测"），分别调用不同 Agent API；调用方通过请求体的 `agent_id` 字段指定
- 若调用方不指定 `agent_id`，回退使用 `bound_agent_id` 作为默认调用目标
- 返回的 `execution_id` 是全局可追溯 ID，可用于后续查询结果

**agent_id 路由规则**：

| 场景 | 实际调用目标 |
| --- | --- |
| 请求体含 `agent_id: "agt_B"` | `agt_B`（调用方指定优先） |
| 请求体无 `agent_id`（或为空） | `bound_agent_id`（默认绑定） |
| `bound_agent_id` 为空（无论是否传 `agent_id`） | 门禁拒绝（`agent_unbound`，409） |

> **设计意图**：`bound_agent_id` 是门禁准入条件，不是限制调用目标的白名单。App 壳内不同功能模块自由指定最适合的 Agent，只要门禁通过即可。

**invoke 响应结构**：
```json
{
  "ok": true,
  "app_id": "expense",
  "agent_id": "agt_xxx",
  "status": "success",
  "content": "分析结果文本",
  "execution_id": "tr-xxx",
  "conversation_id": "app_expense_xxx",
  "trace_id": "tr-xxx"
}
```

### 3.2 通道①（事件驱动，Phase 2）

```
外部事件入站（企业系统/IoT/定时任务）
  → 事件中心验签 + 执行身份确认
  → 匹配 App 订阅的 bound_event_topics
  → 触发 Agent 执行
  → 执行结果写 outcome
  → 通知相关人（出站 A）
```

**绑定声明**：App 在注册记录中声明 `bound_event_topics: ["expense.monthly_report", "expense.anomaly"]`，管理员在管理台配置。

### 3.3 能力声明字段（`ai_app_catalog` 扩展）

当前表已有 `bound_agent_id`，Phase 2 需要扩展：

| 新增字段 | 类型 | 说明 |
| --- | --- | --- |
| `app_type` | VARCHAR(32) | internal / external / native / api_only / event_only |
| `external_url` | VARCHAR(512) | 外链入口 URL（external 型） |
| `bound_event_topics` | TEXT (JSON) | 订阅的事件主题列表 |
| `api_key_enabled` | BOOLEAN | 是否允许 API Key 接入 |
| `invoke_timeout_seconds` | INT | 自定义调用超时（默认 25） |

---

## 4. 目录与生命周期管理

### 4.1 App 状态机

```
         研发建种子
              │
              ▼
         [draft]  ←────────────────────────────┐
              │  管理员审核/配置完成               │  退回草稿
              ▼                                  │
        [published] ──→ 目录可见，可开            │
              │          runtime_enabled 控制执行  │
              │  管理员下架                        │
              ▼                                  │
       [unpublished] ──→ 目录不可见              ─┘
              │  目录下架 ≠ 运行停用
              │  runtime_enabled 仍可独立控制
```

**两个独立开关**：

| 开关 | 控制什么 | 效果 |
| --- | --- | --- |
| `listing_status` | 目录发现 | unpublished → 目录不展示；但直链/API 调用不受影响 |
| `runtime_enabled` | 执行放行 | false → 服务端拒绝所有新执行（门禁 `runtime_disabled`） |

**快速下线 = 两个都关**：先 `runtime_enabled=false` 拒绝新执行，再 `listing_status=unpublished` 从目录消失。

### 4.2 `GET /api/portal/app-center/apps` 目录接口设计

**现有响应**（已实现）：
```json
{
  "items": [
    {
      "app_id": "expense",
      "name": "费用分析",
      "path": "/dashboard/apps/expense",
      "runtime_enabled": true,
      "bound_agent_id": "agt_xxx",
      "listing_status": "published",
      ...
    }
  ]
}
```

**需要补充 `status_badge` 字段**（I3 修复，见 §9）：
```json
{
  "app_id": "expense",
  "status_badge": "可用",
  ...
}
```

`status_badge` 由服务端按以下规则计算：

| 条件 | status_badge |
| --- | --- |
| `listing_status=published` AND `runtime_enabled=true` AND `bound_agent_id` 非空 | `可用` |
| `listing_status=published` AND `runtime_enabled=true` AND `bound_agent_id` 为空 | `示意` |
| `listing_status=published` AND `runtime_enabled=false` | `停用` |
| `listing_status=draft` | `草稿`（仅管理端可见） |
| `listing_status=unpublished` | 不返回（过滤掉） |

### 4.3 管理端 API 完整清单

| 方法 | 路径 | 功能 | 权限 |
| --- | --- | --- | --- |
| GET | `/admin/apps` | 全部 App 列表（含草稿/下架） | admin |
| GET | `/admin/apps/{app_id}` | 单 App 详情（含完整配置） | admin |
| POST | `/admin/apps` | 新建 App（Phase 2：管理台向导） | admin |
| PATCH | `/apps/{app_id}/runtime` | 运行停用/启用 | admin |
| PATCH | `/apps/{app_id}/listing` | 上架/下架/草稿 | admin |
| PATCH | `/apps/{app_id}/binding` | 绑定/解绑 Agent | admin |
| PATCH | `/apps/{app_id}/meta` | 修改名称/描述/图标等展示信息（Phase 2） | admin |
| GET | `/admin/audit` | 变更审计记录 | admin |
| GET | `/admin/audit/{app_id}` | 单 App 审计记录 | admin |

---

## 5. 运行门禁（Gate）

门禁是所有 App 执行的强制入口，逻辑顺序不可颠倒：

```
assert_app_callable(user, app_id):
  1. app_id 在登记表？            → 否：unknown_app (404)
  2. 用户已登录（user_id 有效）？  → 否：unauthenticated (401)
  3. runtime_enabled = true？     → 否：runtime_disabled (403)
  4. 用户有 open 权限码？         → 否：open_denied (403)
     （admin 恒通过；permissions 缺省时不拦）
  5. require_agent_binding 时，   → 否：agent_unbound (409)
     bound_agent_id 非空？
  → 通过：返回 AppRecord
```

**门禁错误码字典**（前端必须按此处理）：

| code | http_status | 含义 | 前端展示建议 |
| --- | --- | --- | --- |
| `unknown_app` | 404 | App 未注册或已删除 | "应用不存在" |
| `unauthenticated` | 401 | 未登录 | 跳登录页 |
| `runtime_disabled` | 403 | 管理员已停用 | "应用暂停服务，请稍后再试" |
| `open_denied` | 403 | 无打开权限 | "您暂无权限使用此应用" |
| `agent_unbound` | 409 | 未绑定 Agent | "功能配置中，请联系管理员" |
| `invoke_timeout` | 504 | 调用超时 | "分析耗时较长，请稍候重试" |
| `agent_not_ready` | 502 | Agent 返回非完成状态 | "Agent 执行未完成，请重试" |

### 5.1 多实例一致性（I2 修复要求）

**问题**：当前 `assert_app_callable` 读内存 `_APP_REGISTRY`，管理员在实例 A 停用 App，实例 B 的内存不更新，门禁在 B 上失效。

**修复方案**：`assert_app_callable_async` 路径改为每次从 DB 读单行（代价极低），彻底消除多实例漂移。

```python
async def get_app_record_from_db(app_id: str) -> Optional[AppRecord]:
    """每次读库，确保多实例一致；结果不缓存。"""
    row = await fetch_row_by_app_id(app_id)
    if row is None:
        return None
    rec = row_to_record(row)
    # env 绑定覆盖仍生效
    override = _env_bound_agent_id(app_id)
    if override:
        return replace(rec, bound_agent_id=override)
    return rec
```

内存 `_APP_REGISTRY` 仅作 DB 建表前的降级回退，表存在后以 DB 为准。

**未来优化（Phase 2）**：Redis 短 TTL 缓存（5-10 秒）或 Pub/Sub 失效通知，替代每次 DB 读。

---

## 6. invoke 执行链

### 6.1 完整执行流程

```
POST /apps/{app_id}/invoke
  │
  ├─ 1. 门禁（assert_app_callable_async）
  │      ├─ 读 DB 获取 AppRecord（含 runtime_enabled + bound_agent_id）
  │      └─ 权限检查
  │
  ├─ 2. 超时保护（asyncio.wait_for, timeout=25s）
  │      └─ run_app_agent(agent_id, prompt, user_info, app_id)
  │             └─ agent_service.chat_completion(...)
  │
  ├─ 3. 状态校验（非 success/ok/done/completed → 502）
  │
  ├─ 4. 审计写入（成功和失败均记录）
  │      └─ AppCenterAuditService.log(action="invoke", ...)
  │
  └─ 5. 返回结果
         { ok, app_id, agent_id, status, content, execution_id, ... }
```

### 6.2 超时处理（I1 修复要求）

```python
import asyncio

INVOKE_TIMEOUT_SECONDS = 25  # 从 settings 读，可配置

async def invoke_app_channel2(user, app_id, *, prompt=None, agent_id=None):
    record = await assert_app_callable_async(user, app_id, require_agent_binding=True)
    # agent_id 路由：调用方显式指定优先，回退到 App 注册的默认绑定
    resolved_agent_id = (agent_id or "").strip() or str(record.bound_agent_id)
    text = resolve_prompt(prompt, app_id)
    try:
        run = await asyncio.wait_for(
            run_app_agent(agent_id=resolved_agent_id, prompt=text,
                         user_info=user or {}, app_id=app_id),
            timeout=INVOKE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        # 审计：超时
        await AppCenterAuditService.log(
            app_id=app_id, action="invoke", user=user,
            status_code=504, error_message="invoke_timeout",
        )
        raise AppCenterGateError(
            code="invoke_timeout",
            message="Agent 执行超时，请稍后查询结果",
            http_status=504,
        )
    # ... 后续状态校验 + 成功审计
```

**超时值配置**：`settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS`，默认 25 秒。

**前端配套**：
- 按钮点击后立即禁用（防重复提交）
- 展示 spinner + "分析中…（可能需要 20-30 秒）"
- 504 错误展示："分析耗时较长，请稍候重试"
- 等待期间不允许重复提交

### 6.3 审计字段（I4 修复要求）

invoke 路径（成功和失败）均须写审计：

```python
# 成功
await AppCenterAuditService.log(
    app_id=app_id,
    action="invoke",
    user=user,
    status_code=200,
    detail={
        "agent_id": record.bound_agent_id,
        "execution_id": execution_id,
        "status": status,
        "has_prompt": bool(prompt),
    },
)

# 失败（AppCenterGateError）
await AppCenterAuditService.log(
    app_id=app_id,
    action="invoke",
    user=user,
    status_code=err.http_status,
    error_message=err.code,
    detail={"gate_code": err.code},
)
```

### 6.4 执行记录表（Phase 2）

当前 `execution_id` 只在响应体里，库里没有对应记录。Phase 2 需要建执行记录表：

```sql
CREATE TABLE ai_app_executions (
    id          BIGINT PRIMARY KEY AUTO_INCREMENT,
    execution_id VARCHAR(128) NOT NULL UNIQUE,
    app_id      VARCHAR(64) NOT NULL,
    agent_id    VARCHAR(64),
    user_id     BIGINT,
    status      VARCHAR(32) NOT NULL DEFAULT 'pending',
    prompt_hash VARCHAR(64),              -- 不存原文，只存 hash
    created_at  DATETIME NOT NULL,
    finished_at DATETIME,
    INDEX idx_exec_app_user (app_id, user_id, created_at),
    INDEX idx_exec_status (status, created_at)
);
```

支持"我的历史分析"、"查某次执行结果"能力。

---

## 7. 权限设计

### 7.1 权限码体系

| 权限码 | 含义 | 授权场景 |
| --- | --- | --- |
| `menu:app_center` | 能看到应用中心菜单入口 | 有应用中心使用权的用户 |
| `element:app_center:open` | 能打开应用中心内任意 App | 通用开放用户 |
| `element:app_center:open:{app_id}` | 能打开特定 App | 细粒度控制 |
| `element:app_center:manage` | 管理台权限（上下架/绑定/停用） | 管理员 |

**判断逻辑**（已实现，确认正确）：
- admin → 恒通过
- `element:app_center:open` 或 `element:app_center:open:{app_id}` 其一满足 → 通过
- `permissions` 字段缺失（未 enrich）→ 不拦截（向后兼容）
- `permissions = []`（enrich 结果为空列表）→ 拦截（open_denied）

### 7.2 enrich 失败降级（I5 修复要求）

**当前错误行为**：
```python
except Exception:
    out["permissions"] = []  # 拦截所有用户 → 业务全断
```

**修复后行为**：
```python
except Exception:
    logger.warning("enrich permissions failed, falling back to no-block")
    # 不设 permissions，保持 None → 门禁走"不拦"分支
    pass
```

**原则**：基础设施抖动（DB 超时）不能放大为业务不可用。enrich 失败 = 权限状态未知 = 不拦截（宁可放行，不要全断）。

---

## 8. 前端设计

### 8.1 应用中心目录页（AppCenter.vue）

**数据流**：
```
onMounted
  → GET /api/portal/app-center/apps
  → 服务端返回已过滤（unpublished 不返回）+ status_badge 字段
  → 前端用服务端数据渲染（不用硬编码 status）
  → 加载失败时回退本地 APP_CENTER_CATALOG 种子
```

**status_badge 渲染规则**：

| status_badge | 展示 | 样式 |
| --- | --- | --- |
| `可用` | 绿色徽标 | `bg-emerald-50 text-emerald-700` |
| `示意` | 蓝色徽标 | `bg-blue-50 text-blue-700` |
| `停用` | 灰色徽标 + 禁用点击 | `bg-slate-100 text-slate-500` |
| `草稿` | 仅管理端可见 | — |

**停用 App 的点击行为**：
- 目录页：显示 "此应用暂停服务" tooltip，不跳转
- 直接访问路由时：从门禁 API 获取 `runtime_disabled` 错误，页面展示"应用暂停服务"

### 8.2 appCenterCatalog.ts 修改要求（I3 修复）

1. `AppCenterItem.status` 改为可选：`status?: AppCenterStatus`
2. 静态数据中各 App 的 `status` 改为 `"占位"`（最保守值）
3. 新增 `status_badge` 字段映射函数：
   ```typescript
   export function resolveStatusBadge(
     serverRecord: ServerAppRecord | null,
     fallback: AppCenterStatus = "占位"
   ): AppCenterStatus {
     if (!serverRecord) return fallback
     const { listing_status, runtime_enabled, bound_agent_id, status_badge } = serverRecord
     if (status_badge) return status_badge as AppCenterStatus
     if (listing_status === "published" && runtime_enabled && bound_agent_id) return "可用"
     if (listing_status === "published" && runtime_enabled) return "示意"
     if (listing_status === "published" && !runtime_enabled) return "停用"
     return fallback
   }
   ```
4. `mapRecordToAppCenterItem` 调用 `resolveStatusBadge`，以服务端值为准

### 8.3 App 页面通用规范

每个 App 页面（站内型）**必须**实现：

| 要求 | 说明 |
| --- | --- |
| 返回按钮 | 跳回 `/dashboard/app-center` |
| 门禁预检 | `onMounted` 时调 `GET /apps/{app_id}` 确认 `callable + gate_code` |
| 加载状态 | 门禁预检和 invoke 过程必须有 loading 状态 |
| 错误展示 | 按门禁错误码字典展示对应文案 |
| 防重复提交 | invoke 进行中禁用按钮 |
| execution_id 展示 | 结果区域展示 `execution_id`（便于追溯） |
| 超时提示 | 504 展示 "分析耗时较长，请稍候重试" |

---

## 9. 数据库设计

### 9.1 现有表（已实现）

**`ai_app_catalog`**（Phase 1 已落地，V233/V133）：
```sql
id              INT PK
app_id          VARCHAR(64) UNIQUE NOT NULL   -- 稳定标识
name            VARCHAR(128) NOT NULL
description     VARCHAR(512)
full_description TEXT
category        VARCHAR(64)
keywords_json   TEXT                           -- JSON array
capabilities_json TEXT                         -- JSON array
path            VARCHAR(256) NOT NULL
icon            VARCHAR(32)
tone            VARCHAR(32)
publisher       VARCHAR(128)
permissions_hint VARCHAR(512)
listing_status  VARCHAR(16) NOT NULL DEFAULT 'draft'
runtime_enabled BOOLEAN NOT NULL DEFAULT TRUE
bound_agent_id  VARCHAR(64)
sort_order      INT NOT NULL DEFAULT 100
created_at      DATETIME NOT NULL
updated_at      DATETIME NOT NULL
```

**`ai_app_catalog_audit_logs`**（V234/V134）：
```sql
id              BIGINT PK
app_id          VARCHAR(64) NOT NULL
action          VARCHAR(64) NOT NULL   -- invoke/runtime/listing/binding
user_id         BIGINT
user_name       VARCHAR(64)
status_code     INT NOT NULL DEFAULT 200
detail          JSON
client_ip       VARCHAR(50)
error_message   TEXT
created_at      DATETIME
```

### 9.2 Phase 2 扩展字段（`ai_app_catalog`）

```sql
ALTER TABLE ai_app_catalog
  ADD COLUMN app_type VARCHAR(32) NOT NULL DEFAULT 'internal'
    COMMENT 'internal/external/native/api_only/event_only',
  ADD COLUMN external_url VARCHAR(512)
    COMMENT '外链型 App 的入口 URL',
  ADD COLUMN bound_event_topics TEXT
    COMMENT '订阅的事件主题 JSON 数组',
  ADD COLUMN api_key_enabled BOOLEAN NOT NULL DEFAULT FALSE
    COMMENT '是否允许 API Key 接入',
  ADD COLUMN invoke_timeout_seconds INT NOT NULL DEFAULT 25
    COMMENT '通道②调用超时秒数';
```

### 9.3 Phase 2 新建表

```sql
-- 执行记录表
CREATE TABLE ai_app_executions (
    id              BIGINT PRIMARY KEY AUTO_INCREMENT,
    execution_id    VARCHAR(128) NOT NULL,
    app_id          VARCHAR(64) NOT NULL,
    agent_id        VARCHAR(64),
    user_id         BIGINT,
    status          VARCHAR(32) NOT NULL DEFAULT 'pending',
    prompt_hash     VARCHAR(64),
    created_at      DATETIME NOT NULL,
    finished_at     DATETIME,
    UNIQUE KEY uk_exec_id (execution_id),
    INDEX idx_exec_app_user (app_id, user_id, created_at),
    INDEX idx_exec_status (status, created_at)
);

-- App 访问统计（可选，Phase 3）
CREATE TABLE ai_app_access_stats (
    id              BIGINT PRIMARY KEY AUTO_INCREMENT,
    app_id          VARCHAR(64) NOT NULL,
    user_id         BIGINT NOT NULL,
    access_date     DATE NOT NULL,
    access_count    INT NOT NULL DEFAULT 1,
    UNIQUE KEY uk_app_user_date (app_id, user_id, access_date)
);
```

### 9.4 迁移文件命名规范

MySQL：`db-prod/V{版本号}-{描述}.sql`
PostgreSQL：`db-prod-pg/V{版本号}-{描述}.sql`
两套必须成对提交，版本号对应。

---

## 10. API 完整规格

### 10.1 用户端

#### `GET /api/portal/app-center/apps`
**描述**：用户目录，已上架 + 按权限过滤

**响应**：
```json
{
  "items": [
    {
      "app_id": "expense",
      "name": "费用分析",
      "path": "/dashboard/apps/expense",
      "runtime_enabled": true,
      "bound_agent_id": "agt_xxx",
      "listing_status": "published",
      "status_badge": "可用",
      "openable": true,
      "description": "费用概览与异常提示的只读分析入口",
      "category": "数据分析",
      "keywords": ["费用", "分析"],
      "capabilities": ["Agent"],
      "icon": "chart",
      "tone": "emerald",
      "publisher": "平台内置",
      "open_permission": "element:app_center:open:expense"
    }
  ],
  "permission_codes": {
    "open": "element:app_center:open",
    "manage": "element:app_center:manage"
  }
}
```

#### `GET /api/portal/app-center/apps/{app_id}`
**描述**：单 App 详情 + 当前用户是否可调用

**响应**：
```json
{
  "app_id": "expense",
  "name": "费用分析",
  "path": "/dashboard/apps/expense",
  "runtime_enabled": true,
  "bound_agent_id": "agt_xxx",
  "callable": true,
  "gate_code": null,
  "open_permission": "element:app_center:open:expense",
  "status_badge": "可用"
}
```

#### `POST /api/portal/app-center/apps/{app_id}/gate`
**描述**：门禁预检（不执行）

**请求**：
```json
{ "require_agent_binding": false }
```

**响应**：
```json
{
  "ok": true,
  "app_id": "expense",
  "name": "费用分析",
  "runtime_enabled": true,
  "bound_agent_id": "agt_xxx",
  "listing_status": "published"
}
```

**错误**（门禁未通过）：
```json
{
  "detail": {
    "code": "runtime_disabled",
    "message": "应用已运行停用，拒绝新执行"
  }
}
```

#### `POST /api/portal/app-center/apps/{app_id}/invoke`
**描述**：通道②，门禁 + 调用 Agent

**请求**：
```json
{
  "prompt": "可选自定义提示",
  "agent_id": "agt_yyy"
}
```

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `prompt` | string | 否 | 自定义分析提示；不传则使用 App 默认提示 |
| `agent_id` | string | 否 | 指定调用的 Agent ID；不传则使用 `bound_agent_id`（门禁仍要求 `bound_agent_id` 非空才放行） |

**响应（成功）**：
```json
{
  "ok": true,
  "app_id": "expense",
  "agent_id": "agt_xxx",
  "status": "success",
  "content": "分析结果...",
  "execution_id": "tr-xxx",
  "conversation_id": "app_expense_xxx",
  "trace_id": "tr-xxx"
}
```

**错误（超时）**：
```json
{
  "detail": {
    "code": "invoke_timeout",
    "message": "Agent 执行超时，请稍后查询结果"
  }
}
```
HTTP 状态码：504

### 10.2 管理端

#### `PATCH /api/portal/app-center/apps/{app_id}/runtime`
**请求**：`{ "runtime_enabled": false }`
**响应**：完整 App 记录（含 `status_badge`）

#### `PATCH /api/portal/app-center/apps/{app_id}/listing`
**请求**：`{ "listing_status": "published" }`  // draft | published | unpublished
**响应**：完整 App 记录

#### `PATCH /api/portal/app-center/apps/{app_id}/binding`
**请求**：`{ "bound_agent_id": "agt_xxx" }`  // null 表示解绑
**响应**：完整 App 记录

#### `GET /api/portal/app-center/admin/audit`
**参数**：`app_id`（可选）、`limit`（默认 50，最大 200）
**响应**：
```json
{
  "items": [
    {
      "id": 1,
      "app_id": "expense",
      "action": "invoke",
      "user_id": 7,
      "user_name": "张三",
      "status_code": 200,
      "detail": { "execution_id": "tr-xxx", "agent_id": "agt_xxx" },
      "created_at": "2026-11-22 10:00:00"
    }
  ]
}
```

---

## 11. 现有问题修复清单（开发任务）

以下问题来自代码评估（详见 `2026-11-22-app-center-redesign.md`），按优先级排序。

### P0（阻断上线）

#### I1：invoke 无超时保护
- **文件**：`app/services/app_center/invoke.py`
- **改动**：用 `asyncio.wait_for` 包装 `run_app_agent`，超时 25s 抛 `AppCenterGateError(code="invoke_timeout", http_status=504)`
- **配置项**：`settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS = 25`
- **测试**：补 `test_invoke_timeout` 用例（mock `run_app_agent` sleep > 25s）

#### I2：多实例内存漂移
- **文件**：`app/services/app_center/catalog.py`、`app/services/app_center/catalog_store.py`
- **改动**：
  1. `catalog_store.py` 新增 `fetch_row_by_app_id(app_id)` 函数
  2. `catalog.py` 新增 `get_app_record_from_db(app_id)` 异步函数（每次读库）
  3. `assert_app_callable_async` 改用 `get_app_record_from_db`（不再依赖内存）
  4. 内存 `_APP_REGISTRY` 仅作 DB 不可用时的降级回退
- **随 I2 一起清**：I6（`_RUNTIME_OVERRIDES` 冗余），`assert_app_callable_async` 改读库后，`_RUNTIME_OVERRIDES` 整个可删除
- **测试**：补多实例场景单测（实例 A 写库停用，实例 B 读库验证门禁生效）

### P1（发版前必修）

#### I3：前后端 status 字段不联动
- **文件**：`app/api/portal/endpoints/app_center.py`、`frontend/src/constants/appCenterCatalog.ts`、`frontend/src/views/AppCenter.vue`
- **改动**：
  1. 后端 `_item_dict` 增加 `status_badge` 字段计算
  2. 前端 `AppCenterItem.status` 改为可选，增加 `resolveStatusBadge` 函数
  3. 静态种子 `status` 全部改为 `"占位"`
  4. `mapRecordToAppCenterItem` 用服务端 `status_badge` 覆盖

#### I4：invoke 路径无审计
- **文件**：`app/services/app_center/invoke.py`
- **改动**：在 `invoke_app_channel2` 的成功路径和所有失败路径（超时、门禁、agent_not_ready）均调用 `AppCenterAuditService.log`
- **测试**：补审计写入验证（mock `AppCenterAuditService.log`，验证调用参数）

#### I5：enrich 失败清空权限
- **文件**：`app/services/app_center/runtime.py`
- **改动**：`enrich_user_app_permissions` 的 `except Exception` 块中不设 `permissions=[]`，改为保留 `None`（即不设此字段），加 `logger.warning`
- **测试**：补 `test_enrich_failure_does_not_block` 用例

### P2（技术债，尽快修）

#### I7：`datetime.utcnow()` 废弃
- **文件**：`app/services/app_center/catalog_store.py`、`app/models/app_catalog.py`、`app/models/app_catalog_audit.py`
- **改动**：
  ```python
  # 改前
  datetime.utcnow()
  # 改后
  from datetime import datetime, timezone
  datetime.now(timezone.utc).replace(tzinfo=None)  # naive datetime，与列类型一致
  ```

---

## 12. 验收标准

### 12.1 通道②主动调用（P0 验收路径）

| 步骤 | 预期结果 |
| --- | --- |
| 未登录访问 `/apps/expense/invoke` | 401 `unauthenticated` |
| 登录后，App `runtime_enabled=false` 时 invoke | 403 `runtime_disabled` |
| 登录后，App 未绑定 Agent 时 invoke | 409 `agent_unbound` |
| 登录后，Agent 执行超过 25s | 504 `invoke_timeout` |
| 登录后，正常配置，invoke 成功 | 200，响应含 `execution_id` |
| 管理员 A 停用 App → 实例 B 立即 invoke | 403 `runtime_disabled`（无缓存漂移） |
| 审计表查看 | invoke 成功/失败均有记录 |

### 12.2 目录状态联动（I3 验收路径）

| 步骤 | 预期结果 |
| --- | --- |
| App `runtime_enabled=true`，`bound_agent_id` 非空 | 目录卡片展示"可用"（绿色） |
| App `runtime_enabled=true`，`bound_agent_id` 为空 | 目录卡片展示"示意"（蓝色） |
| 管理员设 `runtime_enabled=false` | 目录卡片展示"停用"，点击无法进入 |
| 管理员设 `listing_status=unpublished` | 目录不展示该 App |
| 服务端接口失败 | 回退本地种子，所有 status 展示"占位" |

### 12.3 权限降级（I5 验收路径）

| 步骤 | 预期结果 |
| --- | --- |
| 权限 DB 查询超时/失败 | 用户仍可正常打开 App（不被 open_denied） |
| 用户确实无权限码（permissions=[]） | 403 `open_denied`（正常拦截） |

### 12.4 管理操作审计

| 步骤 | 预期结果 |
| --- | --- |
| PATCH runtime | `ai_app_catalog_audit_logs` 有 action=runtime 记录，含 before/after |
| PATCH listing | 有 action=listing 记录 |
| PATCH binding | 有 action=binding 记录 |
| invoke 成功 | 有 action=invoke 记录，含 execution_id |
| invoke 超时 | 有 action=invoke 记录，status_code=504 |

---

## 13. 开发任务拆分建议

建议按以下顺序分配：

| 优先级 | 任务 | 预估工作量 | 依赖 |
| --- | --- | --- | --- |
| P0 | I2：多实例读库 + I6：删冗余 | 中（2-3h） | 无 |
| P0 | I1：invoke 超时 | 小（1h） | 无 |
| P1 | I5：enrich 降级 | 小（30min） | 无 |
| P1 | I4：invoke 审计 | 小（1h） | I1 |
| P1 | I3：status_badge 后端 | 小（1h） | I2 |
| P1 | I3：status_badge 前端 | 小（2h） | I3 后端 |
| P2 | I7：utcnow 技术债 | 小（30min） | 无 |
| Phase 2 | 执行记录表 + 历史查询 | 大（1-2天） | I1/I4 |
| Phase 2 | app_type 字段 + 外链接入 | 大（2-3天） | 无 |

---

## 14. 不变的设计决策（来自总体 ADR，本文不覆盖）

以下来自 `2026-11-20-app-center-mozi-design.md`，本文设计完全兼容：

- 四层职责分离（Mozi / 工作台 / 应用中心 / App）
- `listing_status` ≠ `runtime_enabled`（两字段分立）
- 业务事实不进 catalog；执行/事件记录不替代权威源
- 用户身份与 App 身份（`app_id`）区分；页面组织 ≠ 安全隔离
- 通道①底座（事件路径）已清债，详见 §10 整改记录
- 商店四件套、外链 SSO、出站 B、按 app_id 配额——后期

---

## 附录 A：文件映射

| 职责 | 文件路径 |
| --- | --- |
| App 注册表 + 内存种子 | `app/services/app_center/catalog.py` |
| DB 读写（catalog_store） | `app/services/app_center/catalog_store.py` |
| 运行门禁 + enrich | `app/services/app_center/runtime.py` |
| 通道②执行 | `app/services/app_center/invoke.py` |
| 审计写入 | `app/services/app_center/audit_service.py` |
| API 层 | `app/api/portal/endpoints/app_center.py` |
| ORM 模型 | `app/models/app_catalog.py`、`app_catalog_audit.py` |
| 前端目录常量 | `frontend/src/constants/appCenterCatalog.ts` |
| 目录页 | `frontend/src/views/AppCenter.vue` |
| 费用分析 App（样板） | `frontend/src/views/apps/ExpenseAnalysisApp.vue` |
| invoke 单测 | `tests/services/app_center/test_invoke_channel2.py` |
| 门禁单测 | `tests/services/app_center/test_runtime_gate.py` |

## 附录 B：环境变量

| 变量 | 说明 | 示例 |
| --- | --- | --- |
| `APP_CENTER_EXPENSE_AGENT_ID` | 费用分析 App 绑定 Agent（环境覆盖，优先于 DB） | `agt_xxxx` |
| `APP_CENTER_{APP_ID}_AGENT_ID` | 通用 App Agent 绑定（环境覆盖） | `agt_xxxx` |
| `APP_CENTER_INVOKE_TIMEOUT_SECONDS` | invoke 超时秒数（默认 25） | `30` |
