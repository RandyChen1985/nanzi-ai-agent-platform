---
name: 差旅报销预审
description: 用于预审差旅报销、费用报销（KSCCL/KSCBX 单据）、approval.travel_expense_review 入站、E10 流程详情取数出 AI 总结场景。
enabled: true
group: 审批
---

# 报销预审 · AI 总结

从 E10 流程单据取数后，输出**结论卡 JSON**：全部展示内容承载于 `AI总结` 一个字段的 Markdown。

## 取数

`get_ecology10_expense_detail(request_id="<E10流程数字ID>")`（request_id 是 19 位纯数字，不带冒号/流水后缀；流水号放事件 `run_id`）。
返回 `detail.field_values`（主单+费用明细子表+附件，中文列名）、`detail.approval_values`（审批流水）。`userid` 参数直接传事件中的用户 ID（外部调用必传）。以工具返回为准，禁止臆造。

## 格式选择（先判单据类型，与链路无关）

按单据编号前缀选格式，**不看走的哪条链路、哪个智能体**：

- `KSCBX…`（费用报销单）→ **A · 费用报销格式**
- `KSCCL…`（差旅报销单）→ **B · 差旅报销格式**

两套格式的字段顺序、明细列、过滤/序号规则**严格按** `references/output-contract.md`（含 A/B 完整规格与示例）。

## 三纪律

- **取数纪律**：`get_ecology10_expense_detail` 只调 1 次；数据异常写风险点，不重取、不换参数重试。
- **输出纪律**：只输出一个 JSON（结论卡）；禁叙述、禁思考过程、禁读脚本凑数。
- **格式纪律**：金额千分位；空值显示 `-`；字段名直接开头不加列表符号；按单据编号前缀选 A/B 格式。

## 结论卡

结论卡 JSON 与 AI总结 格式**严格按** `references/output-contract.md`（唯一契约）。
