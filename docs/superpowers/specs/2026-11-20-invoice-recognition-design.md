# 发票 / Invoice 多模态识别（Tool + Skill + 双模式互验）

日期：2026-11-20

状态：已确认设计（待实现）

## 背景

平台已有通用识图能力（`read_image`、非多模态旁路 `multimodal_model_name`），但没有「国内发票 + 海外 Invoice」专用结构化抽取 Tool。`read_image` 只绑定单一默认多模态模型，**模型挂掉即整条识图失败**，且输出为自由文本，不适合报销 / 对账。

用户确认：

- 交付形态选 **C**：Tool 固定吐 JSON；Skill 负责讲解与追问。
- 准确性方案：**B（主抽 + 条件复核）与 C（双模型始终互验）都要实现**，用开关切换。
- `auto` 默认准确优先：校验失败或关键字段低置信即换第二台复核。
- 日志**不新建表**，挂现有会话时间线 / 执行审计 / Observability 三层。

## 目标

1. 新增系统 Tool `recognize_invoice`：读图片或 PDF 首页 → 多模态抽取 → 规则校验 → 按 `verify_mode` 互验 → 返回统一 JSON。
2. 新增 Skill `invoice-recognition`：教模型何时调用、如何解读 `field_status` / `needs_user_confirm`、如何追问；不替代 Tool 抽字段。
3. 容错两层：
   - **可用性**：有序多模态候选链，单模型超时 / 5xx / 空响应 / 禁用 / 非 JSON 时切换下一台。
   - **准确性**：`auto` 条件复核与 `always` 始终互验；冲突字段置空并列入确认清单，**禁止编造**。

## 非目标

- 税务局验真、电子签章校验、发票真伪查询。
- 直接写入 ERP / 报销单 / 财务库（本版只产出 JSON）。
- 改变通用 `read_image` 的对外语义（可复用其读文件与调 VL 的基础设施，职责不合并）。
- 新建独立「发票日志表」。
- PDF 多页全量识别（首版只渲第一页；多页留后续）。

## 架构

```
用户上传票面
    ↓
Agent（可选命中 Skill）
    ↓
recognize_invoice(path, region, verify_mode?)
    ↓
VisionCandidateChain  ──可用性──► primary → secondary → fallbacks…
    ↓
PrimaryExtract (强制 JSON)
    ↓
SchemaNormalize + RuleValidator
    ↓
verify_mode 分支
  auto   → 失败/低置信字段 → SecondaryVerify(争议字段)
  always → SecondaryExtract(全量) → FieldAlign
  off    → 跳过第二台 VL
    ↓
Merge（一致写入 / 冲突 → null + needs_user_confirm）
    ↓
JSON 返回模型 + 结构化元数据写入 process_timeline / traces
    ↓
Skill：讲解 + 逐项追问 needs_user_confirm
```

组件边界：

| 单元 | 职责 | 依赖 |
|------|------|------|
| `recognize_invoice` Tool | 入参校验、编排流水线、返回 JSON | Vision 链、抽取 prompt、校验器、合并器 |
| Vision 候选链 | 解析配置、按序调用多模态、记录失败原因 | `AgentConfigProvider`、模型注册表 |
| 抽取器 | 票种 prompt + 强制 JSON 输出 | Vision 链 |
| 规则校验器 | schema + 确定性业务规则 | 无 LLM |
| 合并器 | 双源对齐、冲突标记 | 无 LLM |
| Skill | SOP / 追问话术 | Tool 输出契约 |
| 可观测挂载 | timeline 元数据、traces、span 属性 | 现有 audit / observability |

## 配置

分类建议与 `multimodal_model_name` 同属 `agent` 组。

| 键 | 含义 | 默认 |
|----|------|------|
| `invoice_vision_primary` | 主视觉模型 | 空 → 回退 `multimodal_model_name` |
| `invoice_vision_secondary` | 第二台（条件复核 / 始终互验） | 空 → 从启用多模态列表自动选一台 ≠ primary |
| `invoice_vision_fallbacks` | 额外可用性兜底（逗号分隔模型名） | 空 |
| `invoice_verify_mode_default` | 系统默认互验模式 | `auto` |

`verify_mode` 生效优先级：

**Tool 入参 > `invoice_verify_mode_default` > `auto`**

可用性候选链构造：

1. `invoice_vision_primary`（或回退的 `multimodal_model_name`）
2. `invoice_vision_secondary`（若与 primary 不同）
3. `invoice_vision_fallbacks` 中剩余启用且类型为 multimodal/vision/image2text 的模型  
去重；跳过未启用或非多模态项。

若链为空：Tool 返回 `ok=false`，`error_code=no_vision_model`。

## Tool 契约

### 名称与注册

- 工具名：`recognize_invoice`
- 注册为系统内置工具（与 `read_image` 同类，进入 `TOOLS_WITH_INTERNAL_LLM`）
- 权限：默认只读类；路径走现有 `validate_safe_path` / 工作区边界

### 入参

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `path` | string | 是 | 工作区内图片或 PDF 路径 |
| `region` | string | 否 | `auto` \| `cn` \| `overseas`，默认 `auto` |
| `verify_mode` | string | 否 | `auto` \| `always` \| `off`；缺省走系统默认 |

支持扩展名首版：`.png` `.jpg` `.jpeg` `.webp` `.gif` `.bmp` `.pdf`（PDF 仅第一页光栅化后再识）。

### 出参（固定 JSON 外壳）

成功与失败都返回同一顶层结构（字符串化给模型时保持合法 JSON）：

```json
{
  "ok": true,
  "error_code": null,
  "error_message": null,
  "region": "cn",
  "region_detected": "cn",
  "verify_mode_applied": "auto",
  "fields": {
    "invoice_code": "…",
    "invoice_number": "…",
    "invoice_date": "2026-11-01",
    "buyer_name": "…",
    "buyer_tax_id": "…",
    "seller_name": "…",
    "seller_tax_id": "…",
    "currency": "CNY",
    "amount_net": 100.0,
    "tax_amount": 13.0,
    "amount_total": 113.0,
    "invoice_no": null,
    "vendor_name": null,
    "vendor_vat": null,
    "bill_to": null,
    "line_items_summary": null
  },
  "field_status": {
    "amount_total": {
      "confidence": "high",
      "source": "agreed",
      "rule_ok": true
    }
  },
  "candidates": {},
  "warnings": [],
  "needs_user_confirm": [],
  "models_used": ["qwen-vl-max", "gpt-4o"],
  "timing_ms": 1820
}
```

字段约定：

- `fields`：国内票与海外 Invoice **共用外壳**；不适用字段为 `null`。`region=cn` 时优先填 `invoice_code` / `invoice_number` / 购销方税号等；`region=overseas` 时优先填 `invoice_no` / `vendor_*` / `currency` 等。
- `field_status.source` 枚举：`primary` \| `secondary` \| `agreed` \| `single_source` \| `needs_user_confirm`。
- `field_status.confidence` 枚举：`high` \| `medium` \| `low` \| `conflict`。
- `candidates`：仅冲突字段出现，形如 `{ "amount_total": [113.0, 112.0] }`。
- `needs_user_confirm`：字段名数组；Skill 必须逐项追问。
- 冲突或未确认：**对应 `fields` 值必须为 `null`**（可用 `candidates` 展示两侧意见），不得取「看起来更像」的一侧悄悄写入。

### 错误码

| `error_code` | 含义 |
|--------------|------|
| `no_vision_model` | 候选链为空 |
| `unsupported_file` | 扩展名或 MIME 不支持 |
| `path_invalid` | 路径越界或不存在 |
| `all_models_failed` | 候选链全部失败 |
| `pdf_render_failed` | PDF 首页渲染失败 |
| `extract_invalid` | 有响应但无法得到可用 JSON（链未耗尽前应先换模型） |

`ok=false` 时 `fields` 可为全 null 或省略业务值，但顶层键仍在。

## 准确性流水线（verify_mode）

### 公共步骤

1. 解析路径与文件类型；PDF → 首页临时图（会话工作区临时文件，用完可删）。
2. 从候选链取主模型做 PrimaryExtract（temperature=0，prompt 强制 JSON）。
3. Schema 规范化（日期 ISO、金额 number、空串→null）。
4. RuleValidator（确定性，不调 LLM），至少包括：
   - 必填关键字段是否缺失（按 region）
   - 日期可解析
   - 金额 ≥ 0；若 net/tax/total 均有值，则 `|net + tax - total|` 在容差内（默认 0.05）
   - CN：税号字符集与长度启发式（不冒充验真）
   - Overseas：currency 为 3 位字母时校验形态
5. 按 `verify_mode` 分支（见下）。
6. Merge → 组装返回；写入可观测元数据。

### `auto`（默认，方案 B）

触发第二台的条件（满足任一）：

- 任一规则校验失败；
- 任一**关键字段**置信为 `low` 或缺失（关键字段：`amount_total`、票号类、开票日期、销方/供应商标识）；
- Primary 在 `region=auto` 下无法判定票种（未给出 `cn`/`overseas` 或自报置信低）：先让第二台**只判定 region**；仍不确定则 `region` 进入 `needs_user_confirm`，不得猜测票种。

第二台只接收**争议字段列表**（或仅 region）+ 原图，要求只返回这些字段的 JSON 片段。合并规则见下节。

### `always`（方案 C）

主、备各做一次全量抽取（备模型从候选链取下一台可用；若仅一台可用则降级为 `single_source` 并 `warnings` 提示「仅单模型，无法互验」）。字段级对齐后合并。

### `off`

不做第二台 VL；仍跑规则校验。失败/低置信字段直接进入 `needs_user_confirm`，并在 `warnings` 说明未启用互验。

### 合并规则（硬约束）

| 情况 | `fields` | `source` | 是否进 `needs_user_confirm` |
|------|----------|----------|------------------------------|
| 两源一致（规范化后相等） | 写入该值 | `agreed` | 否 |
| 仅一源有有效值 | 写入该值 | `single_source` | 关键字段建议是；非关键可否，并 `warnings` |
| 两源冲突 | `null`，`candidates` 保留两侧 | `needs_user_confirm` | 是 |
| 规则失败且无第二意见 | `null` 或保留单源但标冲突语义 | `needs_user_confirm` | 是 |

**禁止**：用平均值、多数投票「猜一个」；金额类冲突必须确认。

## Skill

- 建议 id / 目录名：`invoice-recognition`
- Frontmatter：`name`、`description`（覆盖：发票识别、Invoice、报销识票、票据字段抽取、国内增值税票与海外发票）、`enabled: true`、可选 `group: 财务`
- 正文要求：
  1. 用户要识票时**必须先**调用 `recognize_invoice`，禁止只用 `read_image` 口头编字段。
  2. 先摘要 `region` / `verify_mode_applied` / `models_used` / 警告。
  3. 对 `needs_user_confirm` **逐项**追问，展示 `candidates`；用户确认前不得宣称「已识别无误」或「可入账」。
  4. 用户要求「再严一点 / 双模型核对」→ 传 `verify_mode=always`；要求「快点」→ 可传 `off` 并明示风险。
  5. 详细字段对照表放 `references/cn-fields.md` 与 `references/overseas-fields.md`，保持 SKILL.md 精简。

平台技能 vs 个人技能：**首版落平台技能种子** `data/skills/invoice-recognition/`，开箱可用；个人库不强制复制。

## 日志与可观测（统一落点）

不新建业务日志表。挂载现有三层：

| 层 | 落点 | 内容 | 禁止 |
|----|------|------|------|
| 会话思考卡 | 本轮 `process_timeline` | 结构化 `invoice_metadata`：`verify_mode_applied`、`models_used`、是否触发复核、冲突字段名、`timing_ms`、`ok`/`error_code` | 原图、base64、完整票面敏感原文 |
| 执行审计 | `ai_agent_execution_traces` + `ai_agent_execution_history.process_timeline` | 工具入参摘要、出参 JSON（走现有脱敏）、模型与状态 | 明文过长票面正文可截断 |
| Observability | 现有 span / Langfuse（若开启） | 属性：`invoice.verify_mode`、`invoice.models_used`、冲突字段数、是否 fallback | 同上 |
| 进程日志 | 应用 logger | 异常栈、候选链耗尽 | 禁止打 base64 / 完整票面 |

统一入口：工具完成事件构造 `invoice_metadata`（对齐文件工具的 `file_metadata` 模式），前端时间线优先展示结构化字段，旧日志无该字段时回退普通工具完成文案。

Skill 不单独打业务审计日志。

## 与现有能力关系

- `multimodal_model_name`：primary 未配置时的回退源；旁路管道逻辑不变。
- `read_image`：保持通用识图；发票场景由 Skill 引导改走 `recognize_invoice`。
- 会话主模型 fallback（`get_fallback_llm`）：与本 Tool 视觉链**解耦**；本 Tool 自管视觉候选，不依赖会话是否多模态。

## 测试要求

- 单元：候选链构造与去重、规则校验、合并冲突、三种 `verify_mode` 分支、错误码。
- 工具级：mock VL 响应（主成功/主失败换备/双源冲突/单模型 always 降级）。
- Skill / 前端契约：`invoice_metadata` 字段存在时时间线展示；注册表含 `recognize_invoice`。
- 不依赖真实外网模型的用例打 `no_infrastructure`；需真实多模态的集成测试可选、默认不进 CI 门禁。

## 实施分期

| 阶段 | 内容 |
|------|------|
| P0 | Tool 骨架 + JSON schema + 规则校验 + 可用性候选链 + `auto`/`off` + Skill + timeline 元数据 |
| P1 | `always` 全量互验与字段合并（与 P0 同交付亦可） |
| P2 | 配置台 UI 下拉选主/备模型；PDF 多页策略 |

本设计要求 **B 与 C 均实现**：实现计划默认 **P0+P1 一次交付**；P2 可另开。

## 决策记录

| 决策 | 选择 |
|------|------|
| Tool vs Skill | 两者：Tool 抽 JSON，Skill 打法 |
| 互验模式 | `auto`（B）+ `always`（C）+ `off`，默认 `auto` |
| 冲突处理 | 字段置 null + candidates + 用户确认，不编造 |
| 日志 | 挂现有 timeline / traces / observability，不新建表 |
| PDF | 首版仅第一页 |
| 验真 | 不做 |
