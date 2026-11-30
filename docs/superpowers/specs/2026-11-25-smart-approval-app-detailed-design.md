# 智能审批 App · 应用中心详细设计（供原型）

| 项 | 内容 |
| --- | --- |
| 状态 | **详设草案 · 可交付原型** |
| 日期 | 2026-11-25 |
| 定位 | 应用中心**独立场景 App**（替换/演进现有占位 `approval`） |
| 对接 | 泛微流程引擎 |
| 上游口径 | [`2026-11-25-smart-approval-weaver-design.md`](./2026-11-25-smart-approval-weaver-design.md) |
| 平台框架 | [`2026-11-20-app-center-mozi-design.md`](./2026-11-20-app-center-mozi-design.md)、[`2026-11-22-app-center-detailed-design.md`](./2026-11-22-app-center-detailed-design.md) |
| 读者 | 做 **App 前端原型** 的同学；后端按本文 API 契约对齐 |

---

## 0. 一句话

做一个应用中心里的 **「智能审批」独立 App**：人打开 App → 看待办 → 进详情时**先看 AI 审核/审批内容**，需要时再看原单 → 确认后由平台驱动 **browser 改泛微字段并保存**、再调 **审批 API** 完成流转。  
泛微仍是流程权威；本 App 是智能壳 + 人机确认面 + 编排入口。

---

## 1. 产品边界

### 1.1 做

| # | 能力 |
| --- | --- |
| P1 | 待办列表（审核待办 / 审批待办分 Tab 或分队列） |
| P2 | 单据详情：**AI 主表面** + **原单/附件次表面** |
| P3 | 触发「AI 审核」：产出核查结论、差异、建议变更（结构见 §5） |
| P4 | 人确认后「写入泛微」：编排 browser 代填保存 + 读接口回读结果展示 |
| P5 | 触发「AI 审批建议」：分级分类 + 建议动作（不自动落章） |
| P6 | 人确认后「提交审批」：调泛微审批 API，展示结果 |
| P7 | 本单操作时间线 / 近期执行记录（复用应用中心 execution 思路） |

### 1.2 不做（原型与本期实现均不画）

- 申请人填单助手  
- 在 App 内复刻整张泛微表单编辑器  
- 审批自动点通过、browser 去点「批准」按钮  
- 商店/付费/安装审核等应用中心目录之外的能力  

### 1.3 与现有占位关系

| 项 | 约定 |
| --- | --- |
| `app_id` | 沿用 **`approval`**（目录已有；换壳不改 id） |
| 路由 | 仍为 `/dashboard/apps/approval`（可增加子路由，见 §3） |
| 旧壳 | 现有 `ApprovalApp.vue` 假待办示意 → 按本文信息架构重做原型 |
| 目录文案 | 名称建议改为 **「智能审批」**；分类仍「审批协作」；status 从「占位」改为接线后的真实徽标策略 |

---

## 2. 应用中心登记（Catalog）

### 2.1 推荐登记字段

```yaml
app_id: approval
name: 智能审批
path: /dashboard/apps/approval
open_mode: route
category: 审批协作
capabilities: [Agent, 事件]   # 事件：后续泛微待办推送可走事件中心；原型可先不画
publisher: 平台内置
# 能力绑定（管理端配置，非写死前端）：
#   review_agent_id  → 审核 Agent（读单、OCR/核查、browser 写字段）
#   approve_agent_id → 审批 Agent（建议；无 browser 写字段）
# 若短期只支持单一 bound_agent_id：
#   第一期可只绑审核 Agent；审批建议用 invoke 时传 agent_id 覆盖（平台 invoke 已支持）
```

### 2.2 打开与门禁

与费用分析一致：

1. 用户从应用中心打开 → 路由进 App  
2. App 挂载时调用门禁（`assert_app_callable` / 现有 gate 接口）  
3. 未发布 / runtime 停用 / 无权限 → 顶栏「暂不可用」+ 说明，不发起智能调用  

权限码建议：`element:app_center:open:approval`（与平台 `open_permission` 生成规则一致）。

---

## 3. 信息架构（原型必画页面）

```text
/dashboard/apps/approval
├── ① 工作台（列表）
│     Tab：待审核 | 待审批 | 已处理（可选）
│     行：标题、申请人、金额/摘要、到达时间、AI 状态徽标
└── ② 单据工作台（详情）  /dashboard/apps/approval/cases/:caseId
      ┌─────────────────────────────────────────────┐
      │ 顶栏：返回 · 单号 · 泛微节点 · 刷新          │
      ├──────────────┬──────────────────────────────┤
      │ 主栏（默认）  │ 侧栏 / 次表面（默认收起或次 Tab）│
      │ AI 审核内容   │ 原始单据字段（只读摘要）      │
      │ 或 AI 审批内容│ 附件 / OCR 原件入口           │
      │ 人机操作区    │ 泛微打开链接（可选）          │
      └──────────────┴──────────────────────────────┘
      底：本单时间线（AI 跑批、写入、审批提交）
```

### 3.1 页面① 工作台 · 原型要点

- 顶栏同费用分析：返回应用中心、标题「智能审批」、可用性徽标  
- Tab：**待审核** / **待审批**（必须分；素材与后续动作不同）  
- 列表行字段（建议）：
  - `title`、`applicant_name`、`summary`（如金额）、`arrived_at`
  - `ai_badge`：`未分析` | `审核中` | `待确认写入` | `已写入` | `已出审批建议` | `已提交` | `失败`
- 点击行进入详情，**不要**在列表行直接「通过/退回」（避免无 AI 上下文的假按钮；旧占位壳那种列表通过仅作示意，正式原型删除）

### 3.2 页面② 详情 · 主表面（AI 优先）

**审核态主表面（AI 审核内容）建议区块：**

| 区块 | 内容 | 交互 |
| --- | --- | --- |
| 总览 | 一句话结论 + 风险灯（红/黄/绿） | — |
| 发现列表 | 差异/风险/缺项；每条 severity | 可展开证据 |
| 建议变更 | 字段：显示名、旧值、新值、来源（OCR/规则/AI） | 可勾选/可改新值（产品自定控件） |
| 操作 | 「重新分析」「确认并写入泛微」「仅保存结论」 | 主按钮强调写入 |

**审批态主表面（AI 审批内容）建议区块：**

| 区块 | 内容 | 交互 |
| --- | --- | --- |
| 分级分类 | 类别标签 + 等级 | — |
| 建议动作 | 通过 / 驳回 / 退回补件 + 理由要点 | — |
| 审核摘要 | 是否已写入、关键发现是否已处理 | 链到审核区块只读 |
| 操作 | 「生成/刷新建议」「确认并提交审批」 | 提交前二次确认 |

### 3.3 次表面（原单）

- 默认不抢主栏；用 Tab「原始单据」或右侧抽屉  
- 只读展示读接口返回的关键字段表 + 附件列表  
- 「在泛微打开」外链（若有 url）  

### 3.4 状态机（详情页必须可画）

```text
opened
  → analyzing_review      （调用审核 Agent）
  → review_ready          （展示 AI 审核内容）
  → writing_form          （browser 写入中）
  → write_verified        （回读成功）| write_failed
  → analyzing_approve     （调用审批 Agent）
  → approve_ready
  → submitting            （审批 API）
  → submitted | submit_failed
```

原型可用静态切换这些态；标注每态主按钮可用性。

---

## 4. 端到端流程（与 API 对应）

```mermaid
sequenceDiagram
  participant U as 用户
  participant App as 智能审批App
  participant AC as 应用中心API
  participant SA as 智能审批领域API
  participant RA as 审核Agent
  participant AA as 审批Agent
  participant W as 泛微

  U->>App: 打开待审核单
  App->>SA: GET /cases/{id}
  SA->>W: 读单接口
  W-->>SA: 字段+附件元数据
  SA-->>App: case + snapshot

  U->>App: 开始AI审核
  App->>SA: POST /cases/{id}/review/runs
  SA->>AC: 门禁+编排审核Agent
  AC->>RA: 跑核查（可含OCR工具）
  RA-->>SA: AI审核内容结构化结果
  SA-->>App: run_id + review_content

  U->>App: 确认建议变更并写入
  App->>SA: POST /cases/{id}/writebacks
  SA->>RA: browser填保存（平台已有能力）
  SA->>W: 读接口回读
  SA-->>App: writeback结果

  U->>App: 要审批建议
  App->>SA: POST /cases/{id}/approve/runs
  SA->>AA: 仅建议（无写字段）
  AA-->>App: approve_content

  U->>App: 确认提交
  App->>SA: POST /cases/{id}/submit
  SA->>W: 审批API
  SA-->>App: 提交结果
```

---

## 5. 领域模型（原型可用假数据形状）

### 5.1 Case（单据在本 App 的投影）

```json
{
  "case_id": "case_bx_11842",
  "external": {
    "system": "weaver",
    "request_id": "11842",
    "workflow_id": "wf_expense",
    "node_name": "财务审核",
    "node_role": "review"
  },
  "title": "客户招待费报销",
  "applicant_name": "王磊",
  "summary": "¥3,280.00",
  "arrived_at": "2026-11-25T06:20:00Z",
  "ai_badge": "待确认写入",
  "open_in_weaver_url": "https://oa.example/..."
}
```

`node_role`：`review` | `approve` —— 决定详情默认展示审核面还是审批面。

### 5.2 Snapshot（原单只读摘要）

```json
{
  "snapshot_id": "snap_01",
  "fetched_at": "2026-11-25T06:21:00Z",
  "fields": [
    { "key": "amount", "label": "报销金额", "value": "3280.00" },
    { "key": "vendor", "label": "商户", "value": "某某餐饮" }
  ],
  "attachments": [
    { "id": "att_1", "name": "发票.pdf", "mime": "application/pdf" }
  ]
}
```

### 5.3 ReviewContent（AI 审核内容 · 主表面）

```json
{
  "summary": "金额与发票合计不一致，建议以发票为准改为 3250 后写入。",
  "risk_level": "medium",
  "findings": [
    {
      "id": "f1",
      "severity": "high",
      "title": "金额不一致",
      "detail": "表单 3280，OCR 合计 3250（置信 0.61）",
      "evidence_refs": ["ocr:amount"]
    }
  ],
  "proposed_changes": [
    {
      "field_key": "amount",
      "label": "报销金额",
      "old_value": "3280.00",
      "new_value": "3250.00",
      "source": "ocr_accepted"
    }
  ],
  "raw_agent_text": "可选：保留模型长文供展开"
}
```

### 5.4 ApproveContent（AI 审批内容 · 主表面）

```json
{
  "classification": ["客户招待", "餐饮"],
  "grade": { "level": "medium", "label": "需部门负责人" },
  "suggested_action": "approve",
  "reasons": [
    "财务侧已完成写入核对",
    "同商户近 7 日第 3 笔，建议关注"
  ],
  "review_digest": "已处理金额差异；无未关闭高风险发现"
}
```

---

## 6. API 设计

### 6.1 分层原则

| 层级 | 路径前缀 | 职责 |
| --- | --- | --- |
| 应用中心通用 | `/api/portal/app-center/...` | 门禁、目录、execution 列表、（可选）invoke 通道 |
| 智能审批领域 | `/api/portal/apps/approval/...` | 待办、案卷、审核/写入/审批建议/提交 |

领域 API 内部：校验用户可打开 `app_id=approval`；编排 Agent 时走与费用分析相同的门禁思想（绑定 Agent、runtime）。

> 原型阶段：前端可 **mock** `/api/portal/apps/approval/*`；形状必须与下文一致，便于接线。

### 6.2 应用中心已有 API（App 直接复用）

| 方法 | 路径 | 原型用途 |
| --- | --- | --- |
| GET | `/api/portal/app-center/apps` | 取 `approval` 卡片/openable |
| GET | `/api/portal/app-center/apps/{app_id}` 或现有 describe/gate | 可用性 |
| GET | `/api/portal/app-center/apps/approval/executions` | 「近期记录」若做与费用分析同款 |
| POST | `/api/portal/app-center/apps/approval/invoke` | **可选**：简单「只跑 Agent 出文本」的过渡；正式推荐走领域 runs 接口以便结构化落库 |

说明：费用分析以 `invoke` 为主；智能审批因有 **写入/提交** 等业务动作，**以领域 API 为主**，避免把 browser 写回塞进通用 invoke 的 `content` 字符串里。

### 6.3 领域 API 一览

Base：`/api/portal/apps/approval`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/inbox?role=review\|approve&cursor=&limit=` | 待办列表 |
| GET | `/cases/{case_id}` | 案卷：case + 最新 snapshot + 最新 review/approve 内容 + 状态 |
| POST | `/cases/{case_id}/refresh-snapshot` | 重新拉泛微读接口 |
| POST | `/cases/{case_id}/review/runs` | 启动 AI 审核（异步，返回 run_id） |
| GET | `/cases/{case_id}/review/runs/{run_id}` | 轮询审核结果 |
| POST | `/cases/{case_id}/writebacks` | 确认后写入泛微（body 带变更清单） |
| GET | `/cases/{case_id}/writebacks/{writeback_id}` | 轮询写入/回读 |
| POST | `/cases/{case_id}/approve/runs` | 启动 AI 审批建议 |
| GET | `/cases/{case_id}/approve/runs/{run_id}` | 轮询建议 |
| POST | `/cases/{case_id}/submit` | 确认后调泛微审批 API |
| GET | `/cases/{case_id}/timeline` | 时间线 |

均需登录（与 portal 一致）；无权限 / 应用停用 → 403/409，错误码风格对齐应用中心。

### 6.4 关键请求/响应示例

#### GET `/inbox?role=review`

```json
{
  "items": [
    {
      "case_id": "case_bx_11842",
      "title": "客户招待费报销",
      "applicant_name": "王磊",
      "summary": "¥3,280.00",
      "arrived_at": "2026-11-25T06:20:00Z",
      "ai_badge": "未分析",
      "node_name": "财务审核"
    }
  ],
  "next_cursor": null
}
```

#### POST `/cases/{case_id}/review/runs`

Request:

```json
{ "force": false }
```

Response `202`:

```json
{
  "run_id": "rr_01",
  "status": "pending",
  "case_id": "case_bx_11842"
}
```

#### GET `/cases/{case_id}/review/runs/{run_id}`

```json
{
  "run_id": "rr_01",
  "status": "succeeded",
  "review_content": { "...": "见 §5.3" },
  "execution_id": "可选，关联应用中心执行记录"
}
```

`status`：`pending` | `running` | `succeeded` | `failed`

#### POST `/cases/{case_id}/writebacks`

Request:

```json
{
  "changes": [
    {
      "field_key": "amount",
      "new_value": "3250.00",
      "source": "ocr_accepted"
    }
  ],
  "note": "已人工核对发票"
}
```

Response `202`:

```json
{
  "writeback_id": "wb_01",
  "status": "pending"
}
```

#### GET writebacks/{id}

```json
{
  "writeback_id": "wb_01",
  "status": "verified",
  "message": "回读一致",
  "verified_fields": [
    { "field_key": "amount", "value": "3250.00", "match": true }
  ]
}
```

`status`：`pending` | `running` | `verified` | `mismatch` | `failed`  
（`mismatch`：browser 跑完但回读不一致，原型需有失败态）

#### POST `/cases/{case_id}/approve/runs`

同 review runs，响应带 `approve_content`（§5.4）。

#### POST `/cases/{case_id}/submit`

Request:

```json
{
  "action": "approve",
  "comment": "同意，注意招待频次"
}
```

`action`：`approve` | `reject` | `return`（与泛微侧动作枚举在实现时映射）

Response:

```json
{
  "ok": true,
  "external_status": "submitted",
  "message": "已提交至泛微"
}
```

---

## 7. Agent 编排（实现侧，原型只需知道「会异步出结构」）

| Agent | 绑定 | 允许的能力方向 | 产出 |
| --- | --- | --- | --- |
| 审核 Agent | `review_agent_id` | 读快照、OCR/校验类 Tool、browser 填保存 | `ReviewContent` |
| 审批 Agent | `approve_agent_id` | 读 case/审核结论；**不**挂 browser 写字段 | `ApproveContent` |

- 两套 Agent **分配置**，不要同一 Agent 换提示词兼两职。  
- 应用中心：`app_id=approval` 负责**谁能打开、runtime、绑定哪个 Agent**；细 Tool 装在 Agent 版本上。  
- browser：平台已有，由审核写入编排调用；**本详设不规定字段级策略**（产品可配）。

异步：与费用分析 invoke 类似，前端 **轮询 run/writeback**；建议间隔 1～2s，超时展示失败可重试。

---

## 8. 泛微适配（后端模块，前端无感）

```text
apps/approval 领域服务
  ├── weaver_client.read_request(request_id)      # 已有读接口封装
  ├── weaver_client.submit_approval(...)            # 已有审批 API
  ├── browser_writeback.execute(changes, context) # 平台 browser tools
  └── agents.review / agents.approve                # 经门禁调用
```

适配层把泛微字段映射为 `field_key`；**原型用假映射即可**，但 JSON 键名保持稳定。

---

## 9. 前端路由与文件建议（给原型/实现）

| 路由 | 组件（建议） |
| --- | --- |
| `/dashboard/apps/approval` | `SmartApprovalHome.vue`（或演进现 `ApprovalApp.vue`） |
| `/dashboard/apps/approval/cases/:caseId` | `SmartApprovalCase.vue` |

API 模块建议：`frontend/src/api/smartApproval.ts`（只包 `/api/portal/apps/approval/*`）。  
应用中心通用能力继续用 `appCenter.ts`。

---

## 10. 原型交付清单（给做 App 原型的同学）

请按下列顺序交付可点击 HTML/Vue 原型（假数据即可）：

1. **工作台**：待审核 / 待审批 Tab + 列表 + `ai_badge`  
2. **审核详情主表面**：AI 审核内容（总览/发现/建议变更/主按钮）  
3. **原单次表面**：字段表 + 附件入口（默认非焦点）  
4. **写入中 / 成功 / 回读失败** 三态  
5. **审批详情主表面**：分级分类 + 建议 + 提交确认  
6. **提交成功 / 失败** 态  
7. **空态**：无待办；**不可用态**：应用门禁失败  

标注每个按钮将调用的 API 路径（写在控件旁注释或原型说明层），便于后端对接。

视觉：对齐现有应用中心场景壳（返回应用中心、蓝下划线 Tab、顶栏可用性徽标），参考 `ExpenseAnalysisApp.vue` 密度，**不要**做成纯聊天全屏。

---

## 11. 验收口径（原型通过标准）

- [ ] 从应用中心「智能审批」可进入工作台  
- [ ] 列表分审核/审批；点进详情默认看到 **AI 内容不是整页原单**  
- [ ] 审核主路径可演示：分析 → 确认变更 → 写入中 → 成功/失败  
- [ ] 审批主路径可演示：建议 → 确认提交 → 成功/失败  
- [ ] 所有主按钮旁能对应到 §6.3 某条 API  
- [ ] 无「列表上一键通过」且无 AI 上下文的旧示意  

---

## 12. 与口径文档差异说明

| 口径文档后置项 | 本详设态度 |
| --- | --- |
| browser 细约束 | 仍不规定字段策略；只规定「写入走 writebacks API」 |
| 闸门字段清单 | 由原型在「建议变更」区自行设计控件 |
| 应用中心细白名单 | 只定 `app_id`、门禁、双 Agent 绑定方向 |

---

## 13. 修订记录

| 日期 | 说明 |
| --- | --- |
| 2026-11-25 | 初稿：独立 App + 领域 API + 原型页面与状态机，供外包/同事做 App 原型 |
