# 事件管理能力缺口分析（Mozi vs agent-autoloop）

> 范围：**仅入站事件管理**（来源登记、验签、标准事件、按事件路由、事件列表/审计、管理 UI）。  
> 对照基线：agent-autoloop 的事件插件（`source.ts`）与 `/v1/in/<来源>`。  
> 约束：**企业侧必须以界面配置事件管理**，不能依赖 CLI + JSON-only。  
> 相关对齐：[`enterprise-semantic-layer.md`](./enterprise-semantic-layer.md)（语义层服务 Agent 办事；本文只管「外部世界如何变成可治理事件」这一入口）。  
> 本文是缺口分析，**不承诺排期，不实现产品代码**。  
> **产品取舍（2026-11-19）：** 用户确认方向为「企业事件驱动」→ 下文 P0 视为该补能力，而非可选对照。

---

## 1. 前提：界面配置的事件管理

### 1.1 企业要的是什么

企业内部系统（OA、工单、商城、监控、Git 等）会不断推送「发生了一件事」。企业要的是：

1. **登记来源**：哪个系统、回调地址是什么、谁负责；
2. **验签 / 密钥**：对方怎么证明是自己发的，密钥在哪管、谁能轮换；
3. **翻译成标准事件**：对方 JSON ≠ 平台内部结构；要稳定的 `id` / `type` / `subject` 等；
4. **按事件路由**：哪类事件交给哪个 Agent / 专家团 / 任务语义（规则写清，不是写死在业务系统里）；
5. **可审计**：收到了没有、去重没有、匹配了哪条规则、下游跑到哪；
6. **全部可在管理界面完成**：运维/业务管理员改来源与规则，不要求改仓库里的 `rules.json` 或跑 CLI。

### 1.2 autoloop 事件插件在做什么（对照物）

学习笔记与源码口径一致（`.tmp/agent-autoloop-home/LEARN-事件插件.md`、`docs/plugins.md`、`docs/protocol.md`）：

| 步骤 | autoloop 做法 | 关键证据 |
| --- | --- | --- |
| 入站 Webhook | `POST /v1/in/<来源名>` | `kernel/http.ts` → `webhook()`；测试 `tests/http.test.ts` |
| 来源登记 | `rules.json` → `sources.<名> = { name, adapter? }` | `docs/protocol.md` 规则示例；`kernel/rules.ts` 的 `Source` |
| 适配器 | `plugins/<adapter>/source.ts`：`({ headers, body, secret }) => Event[]` | `examples/plugins/hello-source/source.ts` |
| 验签 | 插件内 HMAC 等；密钥在 `secrets.env` 的 `AGENT_AUTOLOOP_SECRET_<来源>`，**不进规则文件** | `docs/plugins.md`「事件插件」节 |
| 标准事件 | 必填 `id` + `type`；可选 `subject` / `summary` / `detail` / `link`；同来源同 `id` 去重 | `docs/protocol.md`「来源把世界变成事件」 |
| 也可直投标准 JSON | 有来源密钥时 `POST /v1/events`（无需 adapter） | 同上 |
| 路由 | `rules[].when = { source, types }` → `to` Agent | `kernel/rules.ts` 的 `EventFilter` / `typeMatches` |
| 结果查询 | `GET /v1/events/<编号>` → `routed` / `runs` / `paused` | `docs/protocol.md`；`eventOutcome` |
| **管理面** | **无 Admin UI**；靠 CLI + 手改 `rules.json` / `secrets.env` | `docs/protocol.md`：「中台没有界面」 |

一句话：**autoloop 把「入站 → 验签翻译 → 标准事件 → when/to 路由 → 可查结局」做成了内核闭环，但配置面故意是 CLI/JSON。** 企业现在缺的是同一套闭环上的 **Mozi 管理 UI**，而不是再造一套飞书通道。

### 1.3 与语义层的关系（边界一句话）

语义层管的是「企业怎么说业务、Agent 怎么办事」（见语义层文档）。  
事件管理管的是「外部系统怎么把事实送进平台」。  
事件 payload 里若涉及指标/主数据，理想上后续 Agent 办事仍走语义层；**事件入口本身不等于语义层。**

---

## 2. Mozi 现状（仅事件相关）

对照「有 / 部分 / 无」。证据以仓库路由、菜单与模型为准。

| 能力项 | autoloop | Mozi 现状 | 判定 | Mozi 证据 |
| --- | --- | --- | --- | --- |
| 入站业务 Webhook（按来源名） | `POST /v1/in/<source>` | **无**对等入口 | **无** | `app/api/v1/api.py` 挂载的是 `/chat`、`/tasks`、`/chatbi`、`/embed` 等，**没有** `/in` 或事件 ingest 路由 |
| 标准业务事件模型（id/type/subject… + 去重） | 协议级事件 | 无独立「业务入站事件」实体 | **无** | 现有 `event_type` 多见于 `AgentExecutionTrace`（执行轨迹）、MCP/凭据审计等，**不是**外部业务事件信封 |
| 来源适配器（验签 + 字段翻译） | `source.ts` 插件 | 无来源插件层 | **无** | 无 `source` adapter 目录/注册表；外部系统若调聊天 API，需自行拼会话语义 |
| 按事件路由（when.source + types → Agent） | `rules.json` 的 `when` | 无「事件→规则→Agent」配置面 | **无** | 路由能力在对话 Router / 专家团调度（`AgentManagement.vue` 专家团），触发源是人/聊天/定时，不是入站事件类型 |
| 事件列表 / 结局审计 | `status` / `GET /v1/events/:id` | 无业务事件列表页 | **无** | 门户有 `portal/.../audit`、MCP inbound audit（`sys_mcp_inbound_audit_logs`）、聊天日志等——审计对象是**调用/执行**，不是「来源推送的业务事件」 |
| 事件来源管理 UI | 无（CLI/JSON） | 亦无 | **无**（双方都缺 UI；Mozi 还需补能力本身） | 菜单：`frontend/src/router/index.ts` 有 `tasks` / `mcp-service` / `agent-management` / `skills`；**无**「事件来源 / 事件中心」路由或 `menu:event*` |
| 对话 / API 触发 Agent | （非本柱） | **有** | 部分（旁路，不是事件管理） | `app/api/v1/endpoints/chat.py`；需 API Key 的会话触发，**不**提供来源适配、标准事件去重与 when/types 路由 |
| 定时触发 | autoloop `when.cron` / schedule 源 | **有**任务中心 + APScheduler | 部分（旁路） | 菜单 `menu:task_center` → `/dashboard/tasks`（`TaskCenter.vue`）；用户模式 `/dashboard/my-tasks`；调度 `app/services/ai/scheduler_service.py`。**这是 cron，不是入站事件。** |
| Platform MCP「inbound」 | — | **有**，但是另一回事 | 易混淆，勿当成事件管理 | `menu:mcp_service` → MCP 服务台；`sys_mcp_inbound_audit_logs` 审计的是**外部 Client 调 Mozi 能力**，不是「业务系统 webhook → 标准事件 → 派 Agent」 |

### 2.1 结论（一句话）

**Mozi 今天能「被人/定时/API 叫醒 Agent」，不能「被企业业务系统以可治理事件叫醒」。**  
缺的是整条 **Event Ingress + 标准事件 + 来源管理 UI**，而不是缺聊天或定时任务。

---

## 3. 缺口（只谈事件）

优先级按「企业能否用界面把外部系统接进来」排序。

### P0 — 没有就谈不上「事件驱动」

#### P0-1 入站事件入口 + 标准事件模型

- **缺什么**：统一 ingest（类似 `/v1/in/<source_key>` 与/或「已是标准 JSON 的 `/events`」）；持久化标准事件字段；同来源同业务 `id` 幂等去重；接收应答里至少返回平台事件编号、是否重复、命中了哪些路由。
- **为何要界面**：企业要登记来源名、回调 URL、启用状态；运维要能复制「给对方系统的 URL」；不能只改代码发版。
- **建议补什么**：
  - **模型**：`EventSource`（来源）、`InboundEvent`（标准事件信封 + raw 摘要/哈希）、可选 `EventRoute`（见 P0-3）。
  - **API**：公开 ingest（验签后写库）；管理端 CRUD 来源与试投。
  - **管理页**：事件来源列表 / 详情（见 §4）。
- **可复用 Mozi**：API Key / 凭据中心模式（密钥不落前端明文、可轮换）；门户权限码模式（新建 `menu:event_sources` + `element:event:*`）；审计写法可参考 MCP inbound audit 的「只记必要元数据」习惯——**但表与语义要新建，勿混进 MCP 审计表**。

#### P0-2 来源验签与密钥治理

- **缺什么**：每来源独立 secret；适配器/内置策略做 HMAC（或对方约定头）；失败返回 401 且可审计「验签失败次数」；密钥与来源配置分离。
- **为何要界面**：业务系统对接人要轮换密钥、启停来源，不能要求 SSH 改 `secrets.env`。
- **建议补什么**：来源详情页「密钥：生成 / 轮换 / 作废」；试投区展示「签名头名称 + 算法说明」；拒绝明文回显完整 secret（只显示一次）。
- **可复用 Mozi**：用户/系统凭据中心（`app/services/secrets/`、Secret Center UI）的「写时可见、读时掩码、轮换留过渡窗」模式；通知渠道多群改造里「配置在个人中心、密钥不进任务 JSON」的经验可类比到「密钥不进路由规则」。

#### P0-3 事件 → Agent 路由（可配置）

- **缺什么**：`when.source + types`（含 `*` / `prefix.*`）→ 目标 Agent / 专家团 /（可选）固定 prompt/skill 引用；未匹配事件仍落库可查。
- **为何要界面**：路由是业务策略（告警给运维专家团、订单给履约助手），必须给管理员改，不能只在 JSON 文件里。
- **建议补什么**：
  - **模型/API**：路由规则 CRUD；校验来源存在、type 模式合法、目标 Agent 有权限。
  - **管理页**：路由表（来源、类型模式、目标、启停、优先级）；与来源详情联动「本源有哪些规则」。
- **可复用 Mozi**：智能体中心 / 专家团选择器（`AgentManagement.vue` 已有团主与调度范围）；任务中心表单「做什么 / 何时 / 结果发哪」的分段交互可借鉴到「来自谁 / 何种类型 / 交给谁」——**仅 UX 模式复用，数据模型新建**。

### P1 — 可运营、可排障

#### P1-1 事件列表与结局审计

- **缺什么**：按来源/类型/时间/是否路由/是否重复筛选；单条详情：原文摘要、标准字段、命中规则、下游 run/会话链接、错误原因。
- **为何要界面**：对接联调与生产排障第一落点；CLI `status` 对企业不可接受。
- **建议补什么**：事件中心列表页 + 详情抽屉；来源侧只读查询 API（类 autoloop `GET /v1/events/:id`，按来源密钥或门户角色授权）。
- **可复用 Mozi**：聊天日志 / SessionTrace 的「点进看一轮」交互；门户审计页的筛选条。

#### P1-2 适配器策略（内置 + 可扩展）

- **缺什么**：内置常见验签/字段映射（HMAC-SHA256 通用、GitHub/GitLab 风格等）；高级来源可挂自定义翻译（首期可用「映射表 UI」代替上传 TS 插件）。
- **为何要界面**：大部分企业只要「选策略 + 填字段映射」，不应要求开发写 `source.ts`。
- **建议补什么**：来源表单「适配器类型」下拉；字段映射（对方 JSONPath → 标准字段）；「无事件返回空数组」的 ping 行为可配置。
- **可复用 Mozi**：autoloop 的职责边界——**适配器只翻译，不派活、不对外 HTTP**（与 `hello-source` 一致）；执行仍走 Mozi 既有 Agent 运行时。

#### P1-3 试投（Dry-run / 联调）

- **缺什么**：管理页粘贴样例 body → 显示验签结果、翻译后的标准事件、将命中的路由（可不真正派 Agent）；一键「真实投递到测试环境」。
- **为何要界面**：对接方改字段时，管理员当场验证，缩短联调周期。
- **建议补什么**：来源详情「试投」Tab；结果区结构化展示；可选「仅翻译不入库」。
- **可复用 Mozi**：MCP 服务台「使用指南 / 调试」类 Tab 的信息架构。

### P2 — 增强与治理

#### P2-1 来源配额、开关、变更审计

- 启停来源、速率限制、IP/来源白名单（若企业网络要求）；配置变更谁改的、改了什么。
- 界面：来源状态开关 + 变更时间线。
- 可复用：角色权限、`element:*`、既有 audit 表风格。

#### P2-2 与语义层/专家团的显式挂钩（可选）

- 路由目标不仅是 Agent id，还可声明「办事时优先使用的语义能力 / 专家团」。
- **仍属事件路由的增强**，不在本文展开语义层建设。

#### P2-3 自定义适配器包（类 source.ts）

- 当映射表表达不了复杂验签时，再允许受控脚本/插件；**必须以管理界面上传/启停/审计**，禁止「只放服务器目录 + 改 JSON」。
- 对照：autoloop 的插件目录模型可参考职责，**不可照搬无 UI 的安装方式**（`aa add` / 本地 `plugins/`）。

---

## 4. 建议补齐的事件管理能力与界面模块

面向「先能接、能管、能查」的最小产品切片（界面优先）：

### 4.1 菜单与权限（建议）

| 项 | 建议 |
| --- | --- |
| 菜单 | 专业模式新增「事件中心」或「事件来源」：例如 `/dashboard/event-sources`、`/dashboard/events` |
| 权限 | `menu:event_center`；元素权限如 `element:event_source:manage`、`element:event:read`、`element:event_route:manage` |
| 用户模式 | 首期可只给管理员/运维；普通用户不必出现在 `userModeMenu.ts` 五入口里 |

现有菜单参照：`frontend/src/router/index.ts`（`tasks` / `mcp-service` 等）；权限种子风格见 `db-prod/V176-create_agent_menus.sql`、`app/services/menu_seed.py`。

### 4.2 界面模块清单

1. **来源登记**  
   - 列表：名称、source_key、适配器类型、启用态、最近成功/失败时间。  
   - 详情：展示给对方的 ingest URL（`…/in/{source_key}`）、说明文档摘要。

2. **密钥 / 验签**  
   - 生成与轮换；算法与头字段说明；验签失败计数。  
   - 密钥存储走平台密钥能力，不写进路由 JSON。

3. **事件类型与字段映射**  
   - 声明本源会发出的 type 前缀（便于路由下拉与文档）；  
   - 映射：对方字段 → `id` / `type` / `subject` / `summary` / `detail` / `link`。

4. **路由规则**  
   - `source` + `types` 模式 → 目标 Agent/专家团；启停；未匹配策略（仅记录 / 告警）。

5. **试投**  
   - 样例请求、签名助手、翻译预览、路由预览。

6. **事件日志**  
   - 列表与详情；关联到下游会话/任务执行（若已派发）；重复投递标记。

### 4.3 API 能力（管理面 + 入站面，概念级）

| 面 | 能力 |
| --- | --- |
| 入站 | `POST …/in/{source_key}`（原始 webhook）；可选 `POST …/events`（已是标准事件 + 来源凭证） |
| 管理 | 来源 CRUD、密钥轮换、路由 CRUD、试投、事件查询 |
| 查询 | 单事件结局（是否路由、下游状态）——对齐 autoloop `GET /v1/events/:id` 的企业可读版 |

---

## 5. 明确不在本次范围

下列能力 **本次缺口分析不展开、不排入事件管理 P0/P1**（仅作边界说明）：

| 主题 | 说明（一行） |
| --- | --- |
| 出站通知渠道（钉钉/飞书/企微） | Mozi 已有个人中心通知配置 UI；与入站事件无关。 |
| HITL / ask_user_question / 确认卡 | 对话内人机确认；不是事件来源管理。 |
| Agent / Worker 插件体系 | Mozi 已有智能体、工具、MCP、技能；不是 `source.ts`。 |
| 任务中心 / APScheduler / cron | 已有 UI 的定时触发；属另一触发面，不替代入站事件。 |
| Platform MCP inbound | 外部 Client 调 Mozi；勿与业务 webhook 事件混淆。 |
| autoloop 的 CLI-only 运维面、无后台哲学 | **不建议照搬**；企业约束是必须有管理 UI。 |
| 通道插件领卡片、桌面通知 | 出站人机通道；本次不做。 |

**不建议照搬的部分（事件相关）**：把来源与路由只写在仓库 `rules.json`、密钥只放 `secrets.env`、靠 `aa status`/`aa doctor` 排障、用 git clone 安装适配器却无管理页——这些在企业管控下不可作为主路径。

---

## 6. 建议补充路线（短、可落地、界面优先）

1. **先定契约**：标准事件字段 + 去重键（来源 + 业务 id）+ ingest 应答形状（对齐 autoloop 协议思想，落 Mozi API）。  
2. **先做管理闭环 MVP**：来源登记 UI → 密钥 → 通用 HMAC 适配 → 入库列表 → **一条**路由到已有 Agent（人工在试投页验证）。  
3. **再做路由表 UI 与事件详情**（P1），打通「未匹配也可查」。  
4. **最后**再加映射表增强、配额、自定义适配器包（P2）。  

验收口径（产品，非排期）：**管理员不打开终端，也能新增一个来源、配好验签、试投一条样例、看到事件落库并路由到指定 Agent。**

---

## 7. 参考路径

| 材料 | 路径 |
| --- | --- |
| 本文 | `nanzi-ai-agent-platform/docs/architecture/event-management-capability-gap.md` |
| P0 设计说明（方案 A + 异步派发 + AI 配置助手） | `docs/superpowers/specs/2026-11-19-enterprise-event-management-design.md` |
| 语义层对齐 | `nanzi-ai-agent-platform/docs/architecture/enterprise-semantic-layer.md` |
| autoloop 事件插件学习 | `.tmp/agent-autoloop-home/LEARN-事件插件.md` |
| autoloop 协议 / 插件 | `.tmp/agent-autoloop/docs/protocol.md`、`docs/plugins.md` |
| hello-source | `.tmp/agent-autoloop/examples/plugins/hello-source/source.ts` |
