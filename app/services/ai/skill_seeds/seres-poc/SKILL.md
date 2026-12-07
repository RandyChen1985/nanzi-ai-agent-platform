---
name: seres-poc
description: Use when 赛力斯POC、预审商务定点请示报告或请示/报告（通用版）、approval.seres_poc 入站、workflowId=100003460000595896 或 100003460000213896，或用户提到赛力斯请示、商务定点、单价定点预审与 AI 摘要。
enabled: true
group: 审批
---

# 赛力斯POC

赛力斯 OA 智能审批 POC：两条流程共用本技能。主能力是**读单后的信息总结**——先给审批人一段可扫完的 AI 摘要，再给关注点与短建议说明。不做复杂规则引擎，不自动提交。本 POC **只吃样例库**，不连实时 OA。

**延迟约束（必须遵守）**：整次预审目标 **≤2 轮有效工具调用**（定点读 1 个样例文件即可；技能正文已注入时不要再 `read_skill_instruction`）。禁止整文件反复读取、禁止把全量样例库塞进上下文。

## 覆盖流程

| 流程 | workflowId |
| :--- | :--- |
| 商务定点请示报告 | `100003460000595896` |
| 请示/报告（通用版） | `100003460000213896` |

## 强制流程（短路径）

1. **取数（仅样例，定点）**
   - 从入站提取 `request_id` / 外部单号（可从 `external_id` 形如 `seres-poc:<单号>:…` 中截取单号）。
   - **只打开** `references/cases/<单号>.md`（与单号同名；含中文的单号文件名与单号一致）。需要确认路径时可扫一眼 `references/demo-cases.md` **索引表**，但**禁止**把索引或其它样例全文读入上下文。
   - **命中**：只用该文件里的可读字段 + detail JSON。**禁止**调用 `get_weaver_workflow_detail` 或任何实时取数工具。
   - **未命中**（文件不存在 / 索引无此单）：只输出「样例库未收录该单号」结论卡（`decision=manual`）；**禁止**臆造字段，**禁止**改去调 OA，**禁止**为找单再扫全库。
2. **识别文种**：看 `workflow_id` 或字段指纹（商务定点：主题 + 需求单位 + 是否为单价定点；通用请示：请示正文密级 + 内容简介）。
3. **写 AI 摘要**（主阅读；**Markdown 列表**；细节与示例见 `references/output-contract.md`）：
   - 每行：`- **单据**：…` / `- **组织**：…` / `- **费用**：…` / `- **关联**：…` / `- **事项要点**：…` / `- **轨迹**：…`（空行整行省略）。
   - 重点加粗：紧急/秘密、有费用、关键金额、单价定点、整改词；单号/预算单号用 `` `代码` ``。
   - **通用请示**：单据主题取「内容简介」（流程标题常是 `XXXXXXX` 占位）；无费用则省略关联行；秘密级不写正文/简介原文。
   - **商务定点**：单据用「主题」；组织含采购单位/需求单位；费用行必带「单价定点」；事项要点只抽干货，禁止整段粘贴主要内容；轨迹只写前序整改一句。
4. **写关注点**（`reasons[]`）：只列要人盯的点；没有就 `[]`。每项必须是对象 `{ "title", "result", "note", "engine"? }`（`result` 仅 `warn`|`fail`；`title` 短标题；`note` 一两句依据）。**禁止**字符串数组、**禁止**「已通过」句、**禁止**顶层 `checks[]`。
   - 通用常见标题：密级为秘密、紧急程度为紧急、流程标题为占位、部门与简介主体不一致、有费用缺预算单。
   - 商务常见标题：单一来源需说明充分性、增项与原合同衔接、表单定点标志与正文口径、金额口径不一致、前序财务整改未闭环。
   - 未命中样例：`reasons` 可 1 条，如 `title=样例库未收录`、`result=fail`。
5. **写建议说明**（`suggested_comment`）：**2～4 句纯文本**「接下来怎么做」。事实在摘要，盯项在 `reasons`；不要四段标签；涉密不复述正文。
6. **立刻**只输出**一个**结论卡 JSON（`ai_summary` 字段内才是 Markdown；禁止用 \`\`\` 包住整个 JSON）。读完样例后**禁止**再调用任何工具。

## 禁止（控延迟）

- 禁止反复调用 `read_skill_instruction`（技能说明已在本轮上下文则 0 次再读）。
- 禁止打开 / 通读整份历史大样例合集；禁止一次读多个 `cases/*.md`。
- 禁止为「再确认」重复打开同一 `cases/<单号>.md`。
- 禁止挂载或调用 `get_weaver_workflow_detail`、`exec_command` 拉 OA。

## 结论卡字段

必填：`decision`、`suggested_action`、`risk`、`confidence`、`headline`、`ai_summary`、`suggested_comment`、`reasons[]`、`source`（含 `request_id`、`workflow_id`）。

- 扫读顺序：`ai_summary`（主）→ `reasons`（结构化关注点，页面渲染为检查卡）→ `suggested_comment`（短建议）
- `suggested_comment` 不是第二份摘要；关注点详情与示例见 `references/output-contract.md`

映射建议：`approve`←可提交/建议批准；`manual`←转人工；`return`←建议退回补件；`reject`←建议驳回。

## 参考

- `references/demo-cases.md` — **仅索引表**（单号 → 文件）
- `references/cases/<单号>.md` — 单票 detail（每次只读一张）
- `references/output-contract.md` — 摘要、关注点与短建议说明示例
