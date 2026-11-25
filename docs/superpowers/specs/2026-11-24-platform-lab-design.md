# 平台能力验收台（Platform Lab）设计说明

| 项 | 内容 |
| --- | --- |
| 状态 | **M1 已落地（外链 Lab + 开放安全）**；实现见 `MoziApp/platform-lab`，主仓种子 V238/V138 |
| 日期 | 2026-11-24 |
| 读者 | 原型设计师 **与** 做 App 的研发 |
| **产品愿景** | 见下方「愿景」 |
| 目的 | 用一个**真实站内 App**：（1）走通应用中心全逻辑；（2）按场景对数字员工平台做真实 API 调用测试 |
| 形态 | **A 能力矩阵** + **C 跨域剧本**（同 App 双面板，不分期砍掉其一） |
| 前置定位 | [`2026-11-20-app-center-mozi-design.md`](./2026-11-20-app-center-mozi-design.md)、[`2026-11-22-app-center-detailed-design.md`](./2026-11-22-app-center-detailed-design.md) |
| 相关 | 应用中心商店分发对照 [`2026-11-23-app-center-proto-alignment.md`](./2026-11-23-app-center-proto-alignment.md) |
| **全量接口表** | [`2026-11-24-platform-lab-api-inventory.md`](./2026-11-24-platform-lab-api-inventory.md)（Portal+V1，约 790 条；含 open-security） |
| 调用逻辑 | 本文 **§11–§13**（双平面鉴权、**开放与安全**、核心调用链、矩阵/剧本↔API 映射） |
| **开放安全** | [`2026-11-24-app-open-api-security-design.md`](./2026-11-24-app-open-api-security-design.md)；管理台预设 UX：[`2026-11-24-app-open-security-capability-presets-design.md`](./2026-11-24-app-open-security-capability-presets-design.md) |
| **研发交接** | 本文 **§15–§18**（首迭代 / 上架 / 请求样例 / 验收用例） |
| **实现计划** | [`../plans/2026-11-24-platform-lab.md`](../plans/2026-11-24-platform-lab.md) |

---

## 愿景（产品北极星）

> **通过一个真实的场景 App，走通应用中心的逻辑；同时这个 App 能按场景，对数字员工平台发起真实的 API 调用与接口测试。**

拆成两层，缺一不可：

| 层 | 要证明什么 | 怎么证明 |
| --- | --- | --- |
| **① 应用中心逻辑** | 登记 / 上架 / 发现 / 打开 / 门禁 / 绑定 Agent / invoke·结局 / 外链 ticket / 审核·启停·审计 | 本 App 以 `platform-lab` **真实登记**进应用中心，用户从目录打开；矩阵与剧本里**真实走** app-center API，不另开旁路 |
| **② 数字员工平台 API 测试** | 身份、Agent、事件、MCP、任务、通知、知识、ChatBI、凭据、沙箱…齐不齐、通不通 | 同一 App 内按**场景**（矩阵单能力 or 跨域剧本）对 Portal / V1 **真实多服务调用**，可视化请求/响应/关联 ID，暴露缺口 |

```
数字员工平台（Mozi / NanZi）= 能力与契约（水）
应用中心                 = 场景 App 的登记、发现与门禁
本 App（platform-lab）   = 真实容器：既验证「中心怎么管壳」，又验证「壳怎么调水」
```

**不是**：又一个行业 demo 页，或只做 UI 假数据的接口说明书。  
**是**：可上架的真实 App + 数字员工平台 API 的场景化测试台。

---

## 0. 一句话与硬边界

**一句话**：App 只负责可视化与试跑编排；作为应用中心上的**真实登记壳**走完中心逻辑；**运行时必须真实调用数字员工平台多服务**；矩阵证明「单能力契约」，剧本证明「跨服务串联」。

对齐平台定位（不可偏离）：

```
平台（Mozi）= AI 能力底座（水）
场景 App   = 可替换交互壳（容器）
```

### 0.1 真实多服务调用（硬性）

| 必须 | 禁止 |
| --- | --- |
| 点「运行」即发真实 `fetch`/`axios` 到当前环境 `/api/portal/*` 或 `/api/v1/*` | 用前端假 JSON 冒充通过（**仅 HTML 原型稿允许 mock**） |
| 跨剧本步骤用上一步返回的真实 `execution_id` / `event_id` 等往下传 | 剧本「模拟成功」跳过中间服务 |
| 失败展示真实 HTTP 状态、错误体、超时；依赖未起（Redis/DB/Agent）原样暴露 | 吞掉错误画成绿勾 |
| 通道①优先真 Webhook：`POST /api/v1/events/in/{source_key}` + HMAC；dry-run 仅作管理面辅测 | 只用 dry-run 宣称「事件全链路已通」 |
| 通道②走真实 gate → invoke → 轮询 outcome（后台真调已发布 Agent） | 本地拼一段假 analysis 文本 |

「多服务」在本平台落地时至少会穿过：

```text
Lab UI → Portal/V1 网关 →（鉴权/权限）→ 业务服务
        → MySQL/PG（catalog、事件、执行记录…）
        → Redis（队列、invoke 结果、ticket…）
        → Agent 运行时 / MCP / 通知通道 / 沙箱（按剧本涉及）
```

| 做 | 不做 |
| --- | --- |
| 发现缺口：无 API / 401 / 超时 / 契约不清 / 下游服务挂 | 替代「事件中心 / 智能体中心 / MCP / 任务」等完整管理后台 |
| 一键试跑 + 请求/响应/关联 ID 可视化 | 自建第二套 Agent 运行时或业务权威库 |
| 跨域剧本端到端（事件 → Agent → 通知等） | 行业业务闭环（报销审批真相源等） |
| 缺口登记与导出（给研发补接口用） | 付费商店、评分、安装包分发 |

---

## 1. 产品身份（给原型的注册信息）

| 字段 | 建议值 | 说明 |
| --- | --- | --- |
| `app_id` | `platform-lab` | 稳定标识，上线后不改 |
| 显示名 | **平台能力验收台** | 目录与页头；对外可称「数字员工平台 · 场景验收 App」 |
| 副文案 | 走通应用中心 · 按场景测平台 API | Hero / 卡片一行说明 |
| 分类 | 运维工具 | 或「平台治理」——原型可选，实现时与目录分类对齐 |
| 入口 | `/dashboard/apps/platform-lab` | `app_type=internal` |
| 发布方 | 平台内置 | |
| 打开权限 | 建议仅管理员 / 平台研发 | 原型可标「管理员」；正式权限码实现阶段再定 |
| 能力标签 | Agent · 事件 · API | 目录卡片用 |

登记进**应用中心**发现面；不做成专业侧栏一级菜单（避免与事件中心、智能体中心抢入口）。需要时管理中心可「登记应用」上架。

---

## 2. 信息架构（双面板）

```
平台能力验收台
├── 顶栏：标题 · 环境提示 · 刷新 ·（可选）导出缺口报告
├── 主 Tab
│   ├──【能力矩阵】← A
│   └──【跨域剧本】← C
└── 右侧或底部常驻：试跑抽屉 / 结果面板（请求 · 响应 · 关联 ID · 耗时）
```

### 2.1 能力矩阵（主路径）

- **左**：能力域导航（见 §3）
- **中**：该域下的「能力格」表格或卡片网格
- **右 / 底**：选中格的试跑区（入参表单 + 运行 + 结果）

每一格最少展示：

| UI 元素 | 含义 |
| --- | --- |
| 能力名 | 人话，如「应用门禁 gate」 |
| 方法 + 路径摘要 | 如 `POST /api/portal/app-center/apps/{id}/gate` |
| 状态灯 | 未跑 / 通过 / 失败 / **缺口**（无正式 API 或只能跳管理页） |
| 最近结果摘要 | HTTP 码 · 耗时 · 关键 id |
| 主按钮 | 「试跑」 |
| 次按钮 | 「看契约说明」或「跳转管理页」（仅缺口或治理型） |

### 2.2 跨域剧本

- **左**：剧本列表（见 §4）
- **中**：步骤时间线（1…n），每步绑定一个矩阵能力格或组合调用
- **右**：当前步骤试跑 + 全剧本文本日志
- 顶栏：「从头跑」「从失败步重试」「复制关联 ID 包」

剧本成功标准：最后一步为绿，且能展示跨步关联（如 `event_id` ↔ `execution_id` ↔ 通知 id）。

---

## 3. 能力域清单（矩阵左侧导航）

原型须为每个域画一屏「域首页」（格点列表），不必在第一稿画全量入参表单；入参可用「JSON 编辑器 + 示例填充」统一组件。

| 域 ID | 中文名 | 代表能力（验收点） | 典型 API 面（实现对照，原型写摘要即可） |
| --- | --- | --- | --- |
| `auth` | 身份与会话 | 当前用户、权限码、健康检查 | `/api/portal/.../me`、health |
| `app_center` | 应用中心 | 目录、门禁、invoke、outcome、外链 ticket、管理 listing/runtime | `/api/portal/app-center/*` |
| `events` | 事件中心 | 来源列表、试投、入站列表、派发结局、重放 | `/api/portal/...` 事件入站相关 |
| `agents` | 智能体 | 已发布 Agent 列表、对话/执行入口（只读选中 + 触发） | portal agents / chat 相关 |
| `mcp` | MCP 工具 | 服务列表、工具列表、一次受控调用（若有） | portal mcp |
| `tasks` | 任务调度 | 任务列表、试跑触发、执行状态 | 任务中心相关 API |
| `notify` | 通知触达 | 站内信 / 通道配置只读、一次测试投递（若有安全试投接口） | notifications / broadcast |
| `knowledge` | 知识库 | 库列表、召回试跑 | rag / knowledge |
| `chatbi` | ChatBI | 数据源/数据集只读、一次分析调用（可绑已有 Agent） | chatbi / metadata |
| `secrets` | 凭据中心 | 可见凭据列表（脱敏）、定位试算（若有） | secrets |
| `sandbox` | 沙箱与工作区 | 策略只读、探活（若有） | sandbox / fs 探活类 |
| `skills` | 技能 | 技能列表、发布态只读 | skills / gallery |
| `audit` | 审计 | 最近审计条目拉取 | audit / app-center audit |

**缺口规则（重要）**：

- 若某验收点**没有**稳定 HTTP API，格点状态固定为「缺口」，文案说明「仅有管理 UI / 仅内部服务」，允许「打开管理页」外链，**禁止**在原型里画假成功。
- 矩阵的目标是暴露不完善，不是美化成全绿。

---

## 4. 跨域剧本清单（至少这 4 条）

原型需画出剧本列表 + 其中 **P1** 的完整步骤条高保真；其余可用列表灰态占位。

### P1 · 通道②：应用门禁 → Agent invoke → 查结局

1. 选已上架且已绑定 Agent 的 App（默认可提示 `expense`）
2. `gate` 预检
3. `invoke`（拿 `execution_id`）
4. 轮询 / 查询 outcome
5. 展示结果摘要 + 审计可查提示

**成功**：outcome 终态可见；失败时错误码可读。

### P2 · 通道①：事件试投 → 派发 → 结局

1. 选一个已配置来源（或提示去事件中心创建）
2. 试投 payload
3. 入站记录出现
4. 查派发结局（成功 / 失败 / awaiting）
5. （可选）失败重放

**成功**：能从试投追到 outcome；缺口则标红并写明缺哪类 API。

### P3 · 事件 →（派发绑定）→ Agent → 通知对人

1. 事件试投触发绑定执行
2. 观察到 Agent / 任务侧执行痕迹
3. 通知中心或通道出现一条（或明确「出站未接」缺口）

**成功**：三角关联 id 可复制；任一步无 API 则整剧标记阻塞缺口。

### P4 · 外链 App：ticket →（示意）换 token

1. 选 `app_type=external` 应用
2. 签发 external-ticket
3. 展示 `launch_url` / 过期时间
4. （若环境允许）ticket 换 token 的结果面板

**成功**：ticket 字段完整可复制；不要求真打开第三方站点。

---

## 5. 页面与组件规格（给原型）

### 5.1 整体布局（桌面优先）

- 参考现有应用中心 / 技能工作台密度：**顶栏 + 左导航 + 主区**，不要做成营销落地页。
- 浅色企业后台；状态色：绿通过 / 红失败 / 琥珀缺口 / 灰未跑。
- 避免紫色玻璃拟态；与 NanZi 后台蓝系一致即可。

### 5.2 页头

- 标题「平台能力验收台」
- 副标题一行
- 环境条：当前用户 · 角色 ·（可选）实例 id
- 操作：刷新矩阵状态、导出缺口（CSV/JSON 示意按钮即可）

### 5.3 矩阵格点（建议表格）

列：能力 | API | 状态 | 最近跑 | 操作  

移动端可改为卡片堆叠。

### 5.4 试跑抽屉（统一组件）

分区从上到下：

1. 能力说明（2–3 行）
2. 入参：表单字段 **或** JSON（切换 Tab）
3. 主按钮「运行」；危险操作用二次确认
4. 结果：HTTP 状态 · 耗时 · 响应 JSON（可折叠）· 关联 ID 芯片（可一键复制）
5. 底部：复制为 curl（示意）

### 5.5 剧本步骤条

- 横向或纵向步骤；当前步高亮
- 每步：标题、绑定 API、状态点、「运行此步」
- 全文日志区：按时间追加，步骤失败标红并停止自动连跑（可选手动继续）

### 5.6 空态 / 加载 / 错误

- 域内无格点：说明「该域待登记验收点」
- 加载：骨架或行内 spinner
- 失败：toast + 结果区保留错误体
- 缺口：琥珀空态卡，说明原因 + 可选「去管理页」

---

## 6. 与现有壳的关系

| 现有 | 关系 |
| --- | --- |
| 费用分析 `expense` | 可作为 P1 的默认目标 App，**不是**本验收台本身 |
| 审批 / 摘要 / 运维 stub | 不扩展为业务真场景；可在矩阵里作为「打开站内壳」验收点 |
| 应用管理四栏 | 上架本 App、绑 Agent、审核流照旧；验收台不替代管理台 |
| 事件中心管理页 | 来源创建 / 密钥轮换仍在事件中心；验收台做列表、试投、结局观测 |

---

## 7. 原型交付物清单（请设计师按此出）

放在 `prototypes/` 的自包含 HTML（命名建议：`YYYY-MM-DD-platform-lab.html`），需包含：

1. **总览**：双 Tab（矩阵 / 剧本）框架 + 页头  
2. **矩阵**：至少完整画 `app_center` + `events` 两域格点；其余域左侧可点、主区用「示意数据」  
3. **试跑抽屉**：一套通用组件（成功 / 失败 / 缺口 三态）  
4. **剧本**：P1 全步骤可点；P2–P4 列表可切换到示意步骤  
5. **缺口态**：至少 1 个格点展示「无正式 API」琥珀态  
6. **注释层**（可选 Tab）：给研发的交互说明（不必进生产）

交互保真度：可点击切换域 / Tab / 打开抽屉。**HTML 原型允许 mock 数据**（只验交互与信息架构）。  
**落地实现禁止 mock 冒充通过**——必须真实多服务调用（见 §0.1）。

---

## 8. 实现阶段提示（设计师可不展开，研发预读）

- 前端：新视图 `PlatformLabApp.vue`，路由挂在 `apps/platform-lab`；经应用中心打开。  
- 数据：**一律走现有 portal / v1 client 打真接口**；矩阵元数据（能力 id → method/path/示例 body）可为前端常量表，但「运行」不得短路。  
- 权限：与 `require_admin` 或专用 element 权限对齐，避免普通用户误触试投/invoke。  
- 环境：文档中写明依赖（已发布 Agent、至少一个 event-source、Redis 队列、可选通知通道）；缺依赖时结果区显示真实失败，并提示去哪配置。  
- 测试：前端契约（路由、双 Tab、缺口文案）+ **真实环境烟测**（至少 P1、P2）；登记 `tests/CHECKLIST.md`。  
- **不在本文范围**：补齐平台缺失 API 的后端改造——验收台只负责**暴露**缺口，补接口另开任务。

---

## 9. 成功标准（原型评审用）

评审通过当且仅当：

1. 能一眼看懂：这是**真实 App**，既走应用中心，又按场景测数字员工平台 API——不是业务 demo、不是假数据说明书  
2. 矩阵与剧本两个入口同等可见，无「以后再说」灰掉整块  
3. 事件中心与应用中心在矩阵里是一等公民，不是外链脚注  
4. 缺口态与成功态视觉区分足够强  
5. 设计师能指出：P1 五步分别对应哪类 API 可视化；且本 App 从应用中心打开的路径在原型里可见  

---

## 10. 待原型确认后的下一跳

1. 用户确认本 HTML 原型  
2. 开实现计划（writing-plans）→ 登记 `platform-lab`、接线真 API、补契约测试  
3. 矩阵跑出的「缺口列表」回流为平台 API 补齐 backlog  

---

## 11. 平台接口平面（全貌）

挂载点见 `app/main.py`：

| 平面 | 前缀 / 挂载 | 鉴权 | 谁用 | 在验收台中的角色 |
| --- | --- | --- | --- | --- |
| **Portal** | `/api/portal/*` | 登录会话（Cookie / Bearer）；**应用中心开放调用另见 §11.3** | 控制台、工作台、应用中心壳 / App 机器调用 | **主平面**：矩阵绝大多数格点 |
| **V1 Open API** | `/api/v1/*` | API Key（`v1_secured`）；部分 `public_router` 免登；事件入站另 HMAC | 外部系统、Embed、Webhook、分享访客 | **第二平面**：事件入站、对外 chat、分享、沙箱等 |
| **Platform MCP** | `/mcp` + OAuth 路由（`mcp_platform_router`） | MCP OAuth2 | Cursor 等 MCP 客户端 | 矩阵 `mcp` 域单独验收发现/授权，不混进普通 REST 表 |
| **Echo MCP** | `/mcp/echo` | 测试用 | 研发 | 可选烟测 |
| **根健康** | `/health`（若有）与 Portal `/api/portal/health` | 视实现 | 运维 | `auth`/`health` 域 |

**全量 path 列表**不在本文件展开（过长），统一见：

→ [`2026-11-24-platform-lab-api-inventory.md`](./2026-11-24-platform-lab-api-inventory.md)

扫描口径：`@router.(get|post|put|patch|delete)` + `portal/api.py` / `v1/api.py` 前缀。双装饰器别名路径（如 `/apps/{id}/listing` 与 `/admin/apps/{id}/listing`）会各计一条。

### 11.1 Portal 模块一览（按 `portal/api.py` 注册顺序）

| 前缀 | 模块 | 能力摘要 |
| --- | --- | --- |
| `/auth` | 认证 | 登录 / 登出 / 当前用户 |
| `/dashboard` | 仪表盘 | 概览指标 |
| `/agents` | 智能体 | CRUD、发布、版本、配额相关 |
| `/scenario-templates` | 场景模板 | 模板列表 |
| `/chat` | 对话 | 门户对话、反馈 |
| `/chat-shares` · `/file-shares` | 分享（所有者） | 创建/列表/作废 |
| `/examples` | 问答经验 | Few-shot 案例 |
| `/chatbi-briefs` · `/chatbi-monitors` · `/chatbi-export` | ChatBI 扩展 | 简报 / 监控 / 导出 |
| `/audit` | 审计 | 审计查询 |
| `/metadata` | 元数据 | 表/字段/治理 |
| `/system` · `/system/langfuse` · `/system/instances` | 系统 | 配置、追踪、多实例 |
| `/keys` | API 密钥 | 密钥管理（对接 V1） |
| `/management` · `/roles` · `/menus` · `/departments` | 组织权限 | 用户/角色/菜单/部门 |
| `/prompts` · `/slash-commands` | 提示词 / 指令 | 工厂与快捷指令 |
| `/health` | 健康 | 门户健康检查 |
| `/models` | 模型 | 模型配置 |
| `/tools` | 工具 | API 工具 / 脚本工具 / 导入导出 |
| `/ragflow` | 知识库代理 | RAGFlow 代理 |
| `/mcp` · `/mcp-service` | MCP | 出站 MCP 管理 + 服务台 |
| `/secrets` | 凭据 | 个人/系统凭据（无明文回读原则） |
| `/changelog` | 变更日志 | 产品变更 |
| `/skills*` | 技能 | 平台 / 个人 / 广场 |
| `/memory` | 记忆 | LTM 运维 |
| `/saved-reports` · `/data-portal` · `/workbench` | 数据门户 | 暂存报表、门户、工作台 |
| `/access-requests` · `/resource-square` | 资源治理 | 申请审批、广场 |
| `/portal-prefs` · `/quota` | 偏好 / 额度 | 个人偏好、Token 额度 |
| `/notifications` · `/inbox` · `/broadcast` | 通知 | 通道配置、站内信、群发 |
| `/web-preview` | 网页预览 | 内嵌可达性探测 |
| （无统一前缀，路径自带） | **事件管理** `event_ingress` | `/event-sources` · `/event-routes` · `/inbound-events` |
| `/app-center` | **应用中心** | 目录、gate、invoke、ticket、App 侧事件/通知试投、admin 治理与 **open-security** |

### 11.2 应用开放与安全（Lab / 下游必读）

> 未按本节配齐时，`platform-lab` 调 gate / invoke / 目录 / 外链票 / App 事件试跑 **一律失败**（`open_security_required` 或能力包不足）。**不要**再按「只带登录 Cookie 就能调开放面」写集成。

**管理台配置入口**：`/dashboard/app-center-admin/platform-lab` → Tab **开放与安全**。

| 步骤 | 做什么 | 说明 |
| --- | --- | --- |
| 1 | 开业务预设 | 默认人话预设（细项在「高级」）：**跑智能体** / **外链打开** / **投事件** / **试通知** |
| 2 | 填 IP 白名单 | 机器调用必填；空 = 拒绝一切 App Key 调用。本机联调写 `127.0.0.1` 或 `::1`。**不对浏览器用户出口做白名单** |
| 3 | 轮换 App Secret | 明文只显示一次；请求头 `X-App-Id` + `X-App-Secret` |
| 4 | 运行启用 | `runtime_enabled=true`；停用则全部能力失效 |
| 5 | 保存开放配置 | 管理 API：`PUT .../admin/apps/{id}/open-security` |

**预设 → 能力包（存库仍是 code 数组）**

| 管理台预设 | 写入的包 | Lab 可调的典型 API |
| --- | --- | --- |
| 跑智能体 | `app.catalog.read` + `app.gate` + `app.invoke` | `GET .../apps` · `POST .../gate` · `POST .../invoke` · `GET .../invoke/{id}` |
| 外链打开 | `app.external_ticket` | `POST .../external-ticket` |
| 投事件 | `event.publish` | `POST .../apps/{id}/events/dry-run`（App 侧试跑；生产入站仍走 V1 HMAC） |
| 试通知 | `notify.test` | `POST .../apps/{id}/notify/test`（未接线则标缺口） |

**两种调用方（同一 path）**

| 调用方 | 身份 | 校验 |
| --- | --- | --- |
| 浏览器壳 / Lab 站内 | 登录会话（Cookie / 用户 API Key） | 运行未停用 ∧ 能力包含对应操作；**不验**出口 IP |
| 下游服务 / 脚本 | `X-App-Id` + `X-App-Secret` | 凭证 ∧ 未停用 ∧ 能力包 ∧ **客户端 IP ∈ 白名单** |

管理端 `GET/PUT .../open-security`、`POST .../secret/rotate` **只接受管理员会话**，不用 App Secret。

### 11.3 V1 模块一览（按 `v1/api.py`）

| 前缀 | 模块 | 能力摘要 |
| --- | --- | --- |
| `/chat` | 对话（Key） | 外部调智能体；含 public |
| `/users` | 用户服务 | V1 用户 |
| `/embed` | 嵌入式 | Embed SDK；含 public |
| （schema） | Schema | 元数据 schema 服务 |
| `/tasks` | 定时任务 | 外部任务 API |
| `/chatbi` | ChatBI | 分析 API；含 public |
| `/chat/fs` | 工作区文件 | 浏览器文件系统 |
| `/chat/code-executions` | 代码执行 | 沙箱代码 |
| `/chat/browser` | 服务端浏览器 | 自动化 + viewer |
| `/admin`…（sandbox 路由内） | 沙箱管理 | 策略/探活类 |
| `/events` | **企业事件** | `POST /in/{source_key}` 入站；`GET /{event_id}` 结局 |
| `/share` · `/share/file` | 分享访客 | 免登读会话/文件 |

---

## 12. 核心调用逻辑（验收台必须可视化）

下列链路是「水怎么流」；矩阵单格测节点，剧本测串联。原型需在试跑结果区展示标注的 **关联 ID**。

### 12.1 通道② · 应用中心 invoke（站内壳 → Agent）

**前置**：该 `app_id` 已按 §11.2 完成开放与安全；至少勾「跑智能体」预设（或等价三包）。

```text
浏览器(App 壳 / Lab) 或 下游脚本
  │  会话 Cookie  ——或——  X-App-Id + X-App-Secret（机器另验 IP）
  │  require_app_caller：开放安全已配置 ∧ 能力包含对应操作 ∧（机器）IP 白名单
  ▼
POST /api/portal/app-center/apps/{app_id}/gate
  │  再叠加 assert_app_callable：listing · runtime · open 权限 ·（可选）bound_agent_id
  ▼
POST /api/portal/app-center/apps/{app_id}/invoke
  │  立即返回 pending + execution_id
  │  后台：门禁后再调已发布 Agent（chat_completion 路径）
  │  写 ai_app_executions + Redis/内存 outcome + 审计
  ▼
GET  /api/portal/app-center/apps/{app_id}/invoke/{execution_id}
  │  outcome.state ∈ success|failed|timeout|awaiting|pending
  ▼
结果面板展示 content / error / conversation_id / trace_id
```

关联 ID：`app_id`、`execution_id`、（若有）`conversation_id`、`trace_id`。

可选旁路：

- 目录：`GET /api/portal/app-center/apps`（需 `app.catalog.read`）
- 执行史：`GET .../executions`、`GET .../apps/{id}/executions`
- 外链：`POST .../external-ticket`（需 `app.external_ticket`）→ `POST .../external-token`
- App 事件试跑：`POST .../apps/{id}/events/dry-run`（需 `event.publish`）
- 治理 / 开放安全：`/admin/apps`、`…/open-security`、`…/secret/rotate`、listing|runtime|binding|meta|review|stats|audit

### 12.2 通道① · 事件入站 → 派发 → 结局

**管理面（Portal，管理员）：**

```text
来源 CRUD     GET/POST/PATCH/DELETE /api/portal/event-sources[/{id}]
密钥轮换      POST /api/portal/event-sources/{id}/secret/rotate
映射草稿/发布 PUT  .../mapping/draft · POST .../mapping/publish
映射辅助      POST .../mapping/assist
试投          POST /api/portal/event-sources/{id}/dry-run
路由 CRUD     /api/portal/event-routes[/{id}]
入站观测      GET  /api/portal/inbound-events[/{event_id}]
失败重放      POST /api/portal/inbound-events/{event_id}/replay
```

**生产入站（V1，Webhook，HMAC）：**

```text
外部系统
  │  HMAC 签名 + JSON body
  ▼
POST /api/v1/events/in/{source_key}
  │  verify → map → 幂等落库 → match routes → enqueue Redis
  │  返回 event / event_id / routed / queued / duplicate…
  ▼
dispatch_worker（进程内）
  │  claim queued→dispatching → 调 Agent / 编排 → 写 dispatch 结局
  │  （可选）出站通知对人
  ▼
GET /api/v1/events/{event_id}     ← 对外查结局
或 GET /api/portal/inbound-events/{event_id}  ← 控制台观测
```

关联 ID：`source_key`、`event_id`、`route_id`、`run_id`/`trace_id`、（若有）`notification_id`。

### 12.3 工作台 / V1 对话（Agent 主路径）

```text
Portal: POST /api/portal/chat/...   （会话用户）
   或
V1:     POST /api/v1/chat/...       （API Key）
  │
  ▼
网关：鉴权 → 选 Agent/专家 → SSE/流式或同步
  │  工具：MCP / API 工具 / 脚本 / 沙箱 / 浏览器 / 知识库…
  │  记忆：LTM / session
  ▼
会话消息 + process_timeline +（可选）Langfuse trace
```

验收台对「对话」域建议：**列表 Agent + 一次短 prompt 非流式/可截断试跑**，完整 SSE 工作台体验仍回对话页（避免 Lab 重做聊天 UI）。

### 12.4 MCP

```text
出站（平台调外部 MCP）：
  Portal /api/portal/mcp/*  登记服务、工具、鉴权与探测
  运行时由 Agent 工具循环调用（经凭据中心解析）

入站（外部客户端调 NanZi）：
  /mcp  Streamable HTTP
  mcp_platform_router OAuth2 发现与发牌
```

矩阵「MCP」格点：服务列表 + 一次 tools/list 或平台文档中的探活接口；OAuth 发现单独一格。

### 12.5 通知 / 任务

```text
任务：V1 /api/v1/tasks/* 与门户任务中心（若 portal 另有路由则以清单为准）
通知：Portal /notifications（通道配置）· /inbox · /broadcast
事件派发成功后可写 notification 关联（见 event_outcome）
```

### 12.6 凭据

```text
创建/列表/授权：/api/portal/secrets/*
取值：仅 variable 类型可走 /secrets/{id}/value；credential 密文不回读
绑定：工具/MCP/Header 槽位 → resolver → 审计
```

---

## 13. 矩阵域 ↔ API / 剧本步 ↔ API（接线表）

### 13.1 矩阵域默认烟测（实现常量表种子）

| 域 | 建议首测 API（方法 + path） | 通过判据（摘要） |
| --- | --- | --- |
| `auth` | `GET` 当前用户（auth/me 或等价）· `GET /api/portal/health` | 200 + 用户 id |
| `app_center` | 先确认 §11.2 已配；再 `GET .../apps` · `POST .../gate` · `POST .../invoke` · `GET .../invoke/{id}`；可选 `.../events/dry-run` | 未配开放安全 → `open_security_required`；缺包 → 能力拒绝；配齐后契约错误码可读 |
| `events` | `GET /api/portal/event-sources` · `POST .../dry-run` · `GET /inbound-events` · `GET /api/v1/events/{id}` | 管理面与 V1 结局都能打到 |
| `agents` | `GET /api/portal/agents`（已发布过滤） | 能选出可调 Agent |
| `mcp` | `GET /api/portal/mcp/...`（服务列表） | 列表 200；无服务标空态非缺口 |
| `tasks` | `GET /api/v1/tasks` 或门户等价列表 | 200 |
| `notify` | `GET /api/portal/inbox` 或 notifications 配置 | 200 |
| `knowledge` | ragflow/resource-square 只读列表 | 200 |
| `chatbi` | metadata 或 chatbi 只读入口 | 200 |
| `secrets` | `GET /api/portal/secrets`（脱敏列表） | 无明文 |
| `sandbox` | V1 sandbox 探活或 fs 根列表 | 200 或明确权限错误 |
| `skills` | `GET /api/portal/skills` | 200 |
| `audit` | `GET /api/portal/audit` 或 `.../app-center/admin/audit` | 200 |

其余模块（prompts、quota、menus…）进入矩阵「扩展格」，完整 path 以 inventory 为准；**未出现在 inventory 的能力点标缺口**。

### 13.2 剧本步骤 ↔ API

| 剧本 | 步骤 | API |
| --- | --- | --- |
| **P1** | 选 App | `GET /api/portal/app-center/apps` 或 admin 列表 |
| P1 | 门禁 | `POST /api/portal/app-center/apps/{app_id}/gate` |
| P1 | 调用 | `POST /api/portal/app-center/apps/{app_id}/invoke` |
| P1 | 查结局 | `GET /api/portal/app-center/apps/{app_id}/invoke/{execution_id}` |
| **P2** | 选来源 | `GET /api/portal/event-sources` |
| P2 | 试投 | `POST /api/portal/event-sources/{id}/dry-run` |
| P2 | 入站列表 | `GET /api/portal/inbound-events` |
| P2 | 结局 | `GET /api/portal/inbound-events/{event_id}` 和/或 `GET /api/v1/events/{event_id}` |
| P2 | 重放 | `POST /api/portal/inbound-events/{event_id}/replay` |
| **P3** | 入站 | **真实** `POST /api/v1/events/in/{source_key}`（HMAC；Lab 用用户提供的 source_key + secret 现签，secret 仅内存） |
| P3 | 派发观测 | 等 worker 真实派发后：`GET` inbound detail / `GET /api/v1/events/{event_id}` |
| P3 | 通知 | 查 inbox / outcome 内真实 `notificationId`；未接线则标缺口，不伪造 |
| **P4** | 签发 ticket | `POST /api/portal/app-center/apps/{app_id}/external-ticket` |
| P4 | 换 token | `POST /api/portal/app-center/external-token` |

---

## 14. 给原型 / 研发的使用约定

1. **设计师**：主文 §1–§9 画 UI；§11–§13 保证结果面板能展示 method/path/关联 ID；不必画出全量 inventory。原型 mock 仅限 HTML 稿。  
2. **研发**：矩阵元数据从 inventory 生成或手写子集；**运行路径必须真实多服务**（§0.1）；烟测以 §13 为默认套件；全量回归对 inventory 做覆盖率（已测 / 未测 / 缺口）。  
3. **缺口定义**：inventory 无 path、或仅有管理 UI 无 HTTP、或下游服务未部署导致连不通且无契约 → 琥珀「缺口」；服务暂挂但有 API → 记「失败」而非缺口。  
4. **双平面切换**：Lab 顶栏切换「当前登录会话 → Portal」vs「粘贴 API Key → V1」（Key / HMAC secret 仅存内存，不落库、不进 localStorage）。  
5. **应用开放第三身份（机器）**：测 App Key 路径时在试跑抽屉粘贴 `X-App-Id` / `X-App-Secret`（仅内存）；须先在管理台为该 App 配非空 IP。会话试跑不必填 App Secret，但仍须已勾对应能力预设。  
6. **验收口径**：剧本全绿 = 各步真实 HTTP 成功且关联 ID 可互相追溯；禁止「UI 绿、后端没调」。未完成 §11.2 不算 Lab 环境就绪。

---

## 15. 首迭代范围（发给研发：先做这些）

**原则**：一轮交付必须可演示「应用中心真实打开本 App」+「至少两条真实多服务剧本」。全量 inventory **不**在首迭代做完。

### 15.1 首迭代（M1）——必须交付

| 项 | 范围 |
| --- | --- |
| 壳 | `platform-lab` 登记上架；路由 `/dashboard/apps/platform-lab`；从应用中心可打开 |
| **开放安全** | 管理台为 `platform-lab` 勾「跑智能体」（P1）+ 按需「投事件」；轮换 Secret；本机 IP；运行启用。否则 P1 不可验收 |
| UI | 双 Tab：能力矩阵 + 跨域剧本；统一试跑抽屉（method/path/状态/耗时/JSON/关联 ID） |
| 矩阵域 | 仅 **`app_center`** + **`events`** + **`auth`**（健康/当前用户）；其余域左侧可点，主区显示「M2 扩展」灰态，**不算缺口** |
| 剧本 | **P1**（gate→invoke→outcome）全可跑；**P2**（来源 dry-run→入站→结局，重放可选）全可跑；App 侧 `events/dry-run` 作辅测 |
| 调用 | 全部真实 HTTP；Portal 会话为主；可选 App Secret 机器路径；结果区禁止假绿 |
| 测试 | 前端契约 + P1/P2 手工烟测清单（§18）；CHECKLIST 登记 |

### 15.2 明确推后（M2+）

| 项 | 说明 |
| --- | --- |
| 矩阵其余域 | agents / mcp / tasks / notify / knowledge / chatbi / secrets / sandbox / skills / audit 全量格点 |
| 剧本 P3 | 真 Webhook HMAC 入站 + 通知关联 |
| 剧本 P4 | external-ticket → external-token |
| V1 API Key 顶栏切换 | M1 可只做 Portal 会话；Key 平面 M2 |
| inventory 覆盖率仪表 | 「已测/未测/缺口」统计页 |
| 导出缺口 CSV | 可先「复制 JSON」 |

### 15.3 文件落点（实现时对照）

**形态**：Lab 为 **独立外链应用**（`MoziApp/platform-lab`，Vite `:5174`），经应用中心 `external` + ticket SSO 打开；**不是**主仓内再嵌一套 `PlatformLabApp.vue`。

| 职责 | 路径 |
| --- | --- |
| Lab 页面 / 矩阵 / 剧本 | `MoziApp/platform-lab/src/views/PlatformLabApp.vue` 等 |
| 主仓目录种子 | `db-prod/V238-seed-platform-lab-app.sql` · `db-prod-pg/V138-seed-platform-lab-app.sql`（`app_type=external`，`external_url→5174`） |
| 开放安全本机一键 | `scripts/dev_configure_app_open_security.py` |
| 主仓静态目录兜底 | `frontend/src/constants/appCenterCatalog.ts` · `app/services/app_center/catalog.py` |
| Lab 契约 | `MoziApp/platform-lab` 内 `npm run test` |

---

## 16. `platform-lab` 上架清单（应用中心逻辑）

按顺序执行；任一步失败则首迭代不算通。

1. **迁库**：导入商店字段迁移（若尚未）：MySQL `V236` / PG `V136`；再导入本 App 种子 `V237`/`V137`（计划内给出 SQL 草案）。  
2. **登记字段（种子或管理台「登记应用」）**：

| 字段 | 值 |
| --- | --- |
| `app_id` | `platform-lab` |
| `name` | 平台能力验收台 |
| `path` | `/dashboard/apps/platform-lab` |
| `app_type` | `internal` |
| `listing_status` | 种子可直接 `published`（内置工具）；若走审核流则 `draft`→管理台通过 |
| `runtime_enabled` | `true` |
| `category` | 运维工具 |
| `icon` / `tone` | `tools` / `slate`（或与前端常量一致） |
| `publisher` | 平台内置 |
| `bound_agent_id` | **可空**（Lab 自身可不绑 Agent；P1 测的是目录里**另一个**已绑定 App，默认 `expense`） |
| `capabilities_json` | `["Agent","事件"]` |
| `description` | 走通应用中心 · 按场景测数字员工平台 API |

3. **前端路由**：`name: 'AppPlatformLab'`，`meta.title: '平台能力验收台'`；**不挂** `meta.perm`（与应用中心用户目录同口径：能打开目录就能进壳；壳内危险操作再校验 admin）。  
4. **权限**：打开壳 = 已登录即可；矩阵里 admin 专属接口（review、dry-run 等）失败时展示 403 原文，并提示「需要管理员」。  
5. **发现验收**：登录 → `/dashboard/app-center` → 搜「验收台」或分类「运维工具」→ 打开 → URL 为 `/dashboard/apps/platform-lab`。  
6. **开放安全（硬前置）**：管理台打开 `expense`（P1 目标 App）与（可选）`platform-lab` → **开放与安全**：勾「跑智能体」；轮换 Secret；本机联调填 `127.0.0.1`；保存；确认运行启用。未完成则 gate/invoke 返回 `open_security_required` / 缺包，**不算环境就绪**。  
7. **P1 前置**：管理台为 `expense`（或自选 App）绑定**已发布** Agent，且 `listing_status=published`、`runtime_enabled=true`（并完成上一步开放安全）。  
8. **P2 前置**：事件中心至少 1 个启用中的 `event-source`（映射已发布）；Redis 可用（派发队列）。若测 App 侧 `events/dry-run`，为目标 App 再勾「投事件」预设。

---

## 17. M1 请求 / 响应样例（研发对照）

鉴权（二选一，同一 path）：

- **会话**：浏览器已登录；`axios` 自动带 Cookie（与现网一致）。仍须该 App **已配置开放安全且勾了对应能力包**。  
- **机器**：请求头 `X-App-Id: <app_id>`、`X-App-Secret: <轮换明文>`；客户端 IP 须在白名单。  

Base：当前站点源。

### 17.0 开放安全（管理面，仅管理员会话）

`GET /api/portal/app-center/admin/apps/expense/open-security`  
`PUT` 同 path，Body 示例：`{ "capability_packs": ["app.catalog.read","app.gate","app.invoke"], "ip_allowlist": ["127.0.0.1"] }`  
`POST .../open-security/secret/rotate` → 响应含一次性明文 Secret。

### 17.1 应用中心 · 目录

`GET /api/portal/app-center/apps`  
需能力包 `app.catalog.read`（预设「跑智能体」已含）。

成功：`{ "items": [ { "app_id", "name", "path", "listing_status", "runtime_enabled", "bound_agent_id", ... } ], "permission_codes": { ... } }`  
（实际可能包在 `data` 里，前端用现有 `unwrapAppCenterList`。）  
失败常见：`open_security_required`（未配）、能力包未开。

### 17.2 P1 · 门禁

`POST /api/portal/app-center/apps/expense/gate`  
需包 `app.gate`。Body：`{ "require_agent_binding": true }`  

成功示例字段：`ok`, `app_id`, `runtime_enabled`, `bound_agent_id`, `listing_status`  
失败：HTTP 4xx，`detail.code` 如 `open_security_required` / `capability_not_enabled` / `runtime_disabled` / `not_published` / `agent_not_ready` / `forbidden` / `ip_not_allowed`（机器）。

### 17.3 P1 · 异步 invoke

`POST /api/portal/app-center/apps/expense/invoke`  
需包 `app.invoke`。Body：`{ "prompt": "请用一句话说明你已连通费用分析能力（只读）。" }`  

成功（立即）：`{ "ok": true, "status": "pending", "execution_id": "<uuid>", "app_id": "expense", ... }`  

轮询：`GET /api/portal/app-center/apps/expense/invoke/{execution_id}`  
直到 `outcome.state` ∈ `success|failed|timeout|awaiting`（或业务约定终态）。

### 17.4 P2 · 试投

`POST /api/portal/event-sources/{source_id}/dry-run`  
Body：按该来源映射要求的 JSON（Lab 提供「示例填充」；用户可改）。  

成功：返回 dry-run 结构（含是否会入站/路由提示，以现网 `DryRunResult` 为准）。  

随后：`GET /api/portal/inbound-events?limit=20` → 点选 → `GET /api/portal/inbound-events/{event_id}`。

### 17.5 关联 ID 必须在 UI 展示并可复制

| 场景 | ID |
| --- | --- |
| P1 | `app_id`, `execution_id`, （若有）`conversation_id` / `trace_id` |
| P2 | `source_id`, `event_id`, （若有）`route_id` / dispatch `run_id` |

---

## 18. 验收用例（研发交付勾选）

### 18.1 应用中心逻辑

| ID | Given | When | Then |
| --- | --- | --- | --- |
| AC-01 | 种子/登记已导入，用户已登录 | 打开应用中心，搜索「平台能力验收台」 | 卡片可见，状态非「不可开」 |
| AC-02 | 同上 | 点击打开 | 进入 `/dashboard/apps/platform-lab`，双 Tab 可见 |
| AC-03 | admin | 管理台能看到 `platform-lab` | listing/runtime 可查；审计在操作后有记录（若改过治理字段） |

### 18.2 真实 API · 矩阵

| ID | Given | When | Then |
| --- | --- | --- | --- |
| MX-01 | 已登录 | 矩阵 `auth` 跑健康/当前用户 | 真实 200；结果区有 JSON |
| MX-02 | 目录有 published App | `app_center` 跑「列目录」 | items 为真实数据，非写死 mock |
| MX-03 | 网络断开或故意错 path | 点运行 | 失败态 + 错误体；**不是**绿勾 |
| MX-04 | 非 admin 点 admin API 格 | 运行 | 403/原文；提示需管理员 |

### 18.3 剧本 P1 / P2

| ID | Given | When | Then |
| --- | --- | --- | --- |
| SC-P1-01 | `expense` 已绑已发布 Agent | 剧本 P1「从头跑」 | gate→invoke→outcome 全绿；`execution_id` 三步一致可追溯 |
| SC-P1-02 | `expense` 未绑 Agent | P1 开 require_agent_binding | gate 或 invoke 失败，文案含 agent 相关 code |
| SC-P1-03 | runtime 停用该 App | P1 | 失败，code 可读 |
| SC-P2-01 | 有启用 source + Redis | P2 从头跑 | dry-run 成功；能刷到 inbound；详情可打开 |
| SC-P2-02 | Redis 停 | P2 若依赖队列的步骤 | 真实失败暴露，不假绿 |

### 18.4 回归命令（合并前）

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_platform_lab_contract.py -q
cd frontend && npx vue-tsc --noEmit
# 手工：AC-01/02 + SC-P1-01 + SC-P2-01
```

未跑全量须在 PR / CHECKLIST 写明。

---

## 修订记录

| 日期 | 说明 |
| --- | --- |
| 2026-11-24 | 初稿：A 矩阵 + C 剧本；供原型设计上手 |
| 2026-11-24 | 增补 §11–§14：接口平面、核心调用链、矩阵/剧本接线表；并发布全量 inventory |
| 2026-11-24 | 明确 §0.1 **真实多服务调用**硬性要求；P3 改为真 Webhook+HMAC；区分原型 mock 与落地实现 |
| 2026-11-24 | 写入产品愿景：真实 App 走通应用中心 + 按场景测数字员工平台 API |
| 2026-11-24 | 增补 §15–§18 研发交接；配套实现计划 `plans/2026-11-24-platform-lab.md` |
