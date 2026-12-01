# 事件查结局访问记录 + 来源 IP 策略

| 项 | 内容 |
| --- | --- |
| 状态 | 已批准；实现计划见 `docs/superpowers/plans/2026-12-01-event-outcome-query-access-log-and-ip-policy.md` |
| 日期 | 2026-12-01 |
| 拍板 | 方案 B 查结局访问记录；方案 A 来源详情第四 Tab「IP 策略」 |
| 关联 | `docs/superpowers/specs/2026-11-19-event-outcome-query-design.md`；`2026-11-19-enterprise-event-management-design.md`（原「以后：IP 允许列表」提前本期） |

---

## 1. 问题

1. 管理员能看**入站事件**，但不知道对接方有没有按约定轮询查结局：

   ```text
   GET /api/v1/events/{event}
   Authorization: Bearer <来源密钥>
   ```

   当前该接口只返回结局、不落库，UI 无法回答「对方来没来查」。

2. 事件中心**尚无** IP 限制（企业事件设计里写在「以后」）。应用中心「开放与安全」有 CIDR 白名单，语义是纯允许列表、与事件来源无关。对接需要：**按来源配置 IP 策略**，入站与查结局共用。

---

## 2. 目标 / 非目标

**目标**

- 鉴权成功后的查结局请求留下可查记录（含 IP 拒绝、事件不存在）。
- 门户入站详情能看到该事件的查结局时间线；列表能看出「曾被查询」。
- 每个事件来源可配置有序 IP 规则（允许/拒绝 + 通配）；入站与查结局共用同一套。

**非目标（本期不做）**

- 跨来源全局 IP 策略中心 / 按环境多套策略。
- 入站请求的独立访问日志表（入站 IP 拒只返回 403，不写查结局表）。
- 主动回调对方 URL、实时推送管理员。
- 日志中写入来源密钥或完整 Authorization。
- 401（无/错密钥）写入访问记录（防撞库噪音）。
- 把应用中心 CIDR 白名单组件硬接到事件来源（语义不同：那边是纯 allow + CIDR）。
- 独立顶栏「出站」Tab；不做全站跨来源审计导出（原方案 C）。
- IPv6 通配作为必须验收项（实现期若低成本可顺带支持单地址/`::1`；`0.0.0.0` 只覆盖 IPv4）。

---

## 3. 方案选择（已拍板）

| 议题 | 选择 |
| --- | --- |
| 观测对方是否轮询 | **B**：每次查结局记访问日志（非回调、非全局审计中心） |
| 记哪些结果 | 密钥有效后的 **200 / 404 / IP 拒 403**；**不记 401** |
| IP 策略入口 | **A**：来源详情第四 Tab「IP 策略」，规则 JSON 挂在事件来源上 |
| 作用范围 | **入站 + 查结局**同一套规则 |
| 空策略 | **未配置 = 一律拒绝**；须显式配置；`0.0.0.0` + allow = 放行全部 IPv4 |
| 规则形态 | 每条 `pattern` + `action(allow\|deny)`；支持单 IP、`10.10.*.*` 通配 |
| 匹配顺序 | **自上而下，先匹配先生效**；扫完无命中 → **默认拒绝** |

---

## 4. 数据模型

### 4.1 来源 IP 策略

表 `ai_event_sources` 增列（名称以迁移为准），例如 `ip_policy_json`（JSON，可空）：

```json
[
  { "pattern": "10.10.*.*", "action": "allow" },
  { "pattern": "203.0.113.8", "action": "deny" },
  { "pattern": "0.0.0.0", "action": "allow" }
]
```

约定：

- 有序数组；保存时规范化（去空白、去空行、校验 pattern/action，非法拒绝保存）。
- `pattern`：IPv4 单地址、段通配（`*` 仅整段，如 `10.10.*.*`）、或 `0.0.0.0`（匹配任意 IPv4）。
- `action`：仅 `allow` | `deny`。
- **`null` / `[]` = 未配置 → 一律拒绝**（与「必须配置」一致）。
- 不建外键；历史事件不依赖策略版本快照。

MySQL / PostgreSQL 各增一份迁移（`db-prod/` 与 `db-prod-pg/`，不混用）。

### 4.2 查结局访问记录

新表 `ai_event_outcome_query_logs`（名称以迁移为准）：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID / CHAR(36) | 主键 |
| `event_id` | VARCHAR(36) NULL | 路径中的事件 id |
| `source_key` | VARCHAR(64) NULL | 鉴权命中的来源 |
| `http_status` | INT NOT NULL | `200` / `403` / `404` |
| `deny_reason` | VARCHAR(32) NULL | IP 拒时为 `ip_denied` |
| `matched_rule` | VARCHAR(128) NULL | 命中规则摘要，如 `deny:203.0.113.8`；无命中默认拒可为 `default_deny` |
| `event_status` | VARCHAR(32) NULL | 查询当时入站事件 status 快照（事件存在时） |
| `client_ip` | VARCHAR(64) NULL | 请求方 IP |
| `user_agent` | VARCHAR(512) NULL | 截断后的 UA |
| `created_at` | DATETIME NOT NULL | 查询时间 |

索引：

- `(event_id, created_at)` — 详情时间线
- `(source_key, created_at)` — 本源最近查询（预留）
- `(created_at)` — 清理任务

不建外键（与入站表一致，历史可独立保留）。

---

## 5. 运行时校验顺序

客户端 IP 统一 `AuthService.resolve_client_ip`（与应用中心代理头策略一致）。

### 5.1 入站 `POST /api/v1/events/in/{source_key}`

1. 来源存在且启用，否则按现口径（避免枚举）。
2. **IP 策略**：未配置 / 无命中 / 命中 deny → `403`，业务码如 `ip_denied`；对人话：「来源 IP 未在允许范围内」。
3. HMAC / 验签（失败 `401`）。
4. 映射入库与派发（现有逻辑）。

IP **先于**验签。入站 IP 拒**不**写入 `ai_event_outcome_query_logs`。

### 5.2 查结局 `GET /api/v1/events/{event}`

1. 解析 Bearer → 命中来源；失败 → `401`，**不写日志**。
2. **IP 策略**（对该来源）→ 拒绝则 `403`，**写日志**（`deny_reason=ip_denied`，`matched_rule` 记命中条或 `default_deny`）。
3. 事件存在且属于该来源 → `200` 写日志；否则 `404` 写日志。

写入策略：

- **同步写库**；失败只打 warning，**不阻断**查结局响应。
- 不记录 token / 签名明文。

### 5.3 查结局场景矩阵

| 情况 | HTTP | 写日志 |
| --- | --- | --- |
| 无/错密钥 | 401 | 否 |
| 密钥对 + IP 拒（空策略 / 默认拒 / 命中 deny） | 403 | 是 |
| 密钥对 + IP 过 + 事件不对或不存在 | 404 | 是 |
| 密钥对 + IP 过 + 事件属于本源 | 200 | 是 |

---

## 6. 门户 API

权限与现有 `inbound-events` / 来源管理一致（`element:event_source:manage` 等既有口径）。

1. 来源读写扩展：GET/PATCH（或既有 update）携带 `ip_policy`；保存走规范化校验。
2. `GET /api/portal/inbound-events/{event_id}`  
   - 增加：`outcome_query_count`、`outcome_query_last_at`。
3. `GET /api/portal/inbound-events/{event_id}/outcome-queries`  
   - 分页 `page` / `size`（默认 20，上限 100），`created_at DESC`  
   - 返回：`id, http_status, deny_reason, matched_rule, event_status, client_ip, user_agent, created_at`
4. 列表 `GET /api/portal/inbound-events`：本期加轻量 `outcome_query_count`（含 403/404/200 已记条数）。

---

## 7. 前端

### 7.1 来源详情第四 Tab「IP 策略」

现 Tab：`接入 | 映射 | 路由` → 增 **`IP 策略`**（`DetailTab` 含 `ip_policy`，query `?tab=ip_policy`）。

- 有序列表：pattern + 允许/拒绝 + 上移/下移 + 删除。
- 顶部说明：「自上而下，先匹配先生效；扫完没命中则拒绝。入站与查结局共用。」
- 空态：「未配置 IP，入站和查结局都会被拒绝。」主按钮「添加规则」；次操作「放行全部（0.0.0.0 允许）」。
- 保存：非法 pattern 就地标红；成功轻提示「已保存 IP 策略」。
- 删光规则保存前二次确认：「删光后入站和查结局都会被拒绝」。
- 不展示内部错误码原文给普通人。

### 7.2 入站详情「查结局记录」

- 区块标题：**查结局记录**。
- 空态：「对方还没有用密钥轮询过这条事件的结局。」
- 表格：时间、结果（成功 / 事件不存在 / IP 未允许）、当时事件状态、来源 IP、命中规则摘要（有则显示）。
- 列表行：`outcome_query_count > 0` 时轻提示「已查结局 N 次」（N = 已记日志条数，含曾被 IP 拒绝）。

文案统一用「查结局」，不叫「出站」。

### 7.3 帮助 / 对接说明

补一句：须配置来源 IP 策略；支持单 IP、`10.10.*.*`、`0.0.0.0` 放行全部 IPv4；未配置返回 403。

---

## 8. 保留与清理

- 查结局日志默认保留 **30 天**；优先接现有系统维护 job 按 `created_at` 删除。
- 不做按事件硬上限；密轮询依赖 30 天窗口。

---

## 9. 测试与验收

**自动化**

- 规则匹配单测：单 IP、通配、`0.0.0.0`、顺序先匹配、默认拒绝、空策略拒绝；非法 pattern 拒绝保存。
- 查结局写入契约：200/403/404 写库；401 不写；写库失败不阻断响应。
- 入站 IP 拒返回 403（不写查结局表）。
- 门户分页可读；前端契约：第四 Tab、空态文案、查结局记录区块。
- 迁移 MySQL / PG 双份。
- 更新 `tests/CHECKLIST.md`。

**实机验收**

1. IP 策略 Tab 可增删改排序；空策略下入站与查结局均 403。
2. `0.0.0.0` allow 放行任意 IPv4；`10.10.*.*` 只放行该段。
3. 上条 deny、下条 allow 时，命中上条即拒。
4. 查结局 200/404/403 有日志，401 无；详情时间线与列表 N 次可见。

---

## 10. 刻意不做（复述）

- 不在对接说明 Markdown 里暴露内部审计表名。
- 不把查结局记录做成独立顶栏入口（仍挂在入站详情）。
- 不做「出站消息」并列 Tab。
- 不把应用中心开放安全 UI/CIDR 语义直接复用到事件来源。
