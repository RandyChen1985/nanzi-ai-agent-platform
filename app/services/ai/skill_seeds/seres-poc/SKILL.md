---
name: seres-poc
description: Use when 赛力斯POC、预审商务定点请示报告或请示/报告（通用版）、approval.seres_poc 入站、workflowId=100003460000595896 或 100003460000213896，或用户提到赛力斯请示、商务定点、单价定点预审与 AI 摘要。
enabled: true
group: 审批
---

# 赛力斯POC

赛力斯 OA 智能审批 POC：两条流程共用本技能。主能力是**读单后的信息总结**——先给审批人一段可扫完的 AI 摘要，再给结论、依据、风险提示、建议动作。不做复杂规则引擎，不自动提交。

## 覆盖流程

| 流程 | workflowId |
| :--- | :--- |
| 商务定点请示报告 | `100003460000595896` |
| 请示/报告（通用版） | `100003460000213896` |

## 强制流程

1. **取数**
   - `request_id` 在 `references/demo-cases.md` 样例表中：打开该文件，使用对应 detail JSON。**不要**调用 `get_weaver_workflow_detail`。
   - 否则：调用 `get_weaver_workflow_detail(request_id)`；`ok=false` 时只报告错误，禁止臆造字段。
2. **识别文种**：看 `workflow_id` 或字段指纹（商务定点：主题 + 需求单位 + 是否为单价定点；通用请示：请示正文密级 + 内容简介）。
3. **写 AI 摘要**（给人快速阅读，空字段整行省略）：
   - 单据一行：编号/主题/日期/紧急程度
   - 组织一行：申请人、部门、需求或申请单位
   - 费用一行：有无费用、币种、预算/实际（有则写）
   - 关联一行：预算单、关联流程（有则写）
   - 事项要点：商务定点从「主要内容」抽合同主体、采购内容、目标；通用请示用「内容简介」一句。密级为绝密/机密/秘密时，**不要**把正文/简介原文写进摘要。
   - 轨迹一句（有签字意见时）
4. **写四段意见**（`suggested_comment`）：
   - 结论：可提交 / 转人工 / 建议退回
   - 依据：只引用本单字段与正文原句；**禁止**编造价格基线、合同条款编号
   - 风险提示：缺预算单、金额对不上、无费用却出现支付表述、密级较高等；末尾固定一句「价格基线与合同范本未接入，本意见不判断价格是否合理。」
   - 建议动作：与结论一致；有明显硬伤才建议退回，否则不确定就转人工
5. 只输出**一个**结论卡 JSON，不要 Markdown 围栏以外的文字。

## 结论卡字段

必填：`decision`、`suggested_action`、`risk`、`confidence`、`headline`、`ai_summary`、`suggested_comment`、`reasons[]`、`source`（含 `request_id`、`workflow_id`）。

映射建议：`approve`←可提交；`manual`←转人工；`return`←建议退回。

## 参考

- `references/demo-cases.md` — 脱敏样例（模拟入站；含商务定点与通用请示）
- `references/output-contract.md` — 摘要与四段式示例
