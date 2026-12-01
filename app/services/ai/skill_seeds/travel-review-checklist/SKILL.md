---
name: travel-review-checklist
description: Use when 预审出差申请、approval.travel_review 入站、固定检查清单结论卡，或用户提到出差单审核、差旅驳回/退回、workflowId=63 等待审场景。
enabled: true
group: 审批
---

# 差旅预审检查清单

## 何时使用

出差申请（出差流程）预审、事件中心差旅入站、需按固定目录产出结论卡时启用本技能。

## 强制流程

1. **先取数**：调用平台工具 `get_weaver_workflow_detail(request_id)`，`request_id` 为入站/消息中的工单号（business_key）。只采信返回 JSON；`ok=false` 时只报告错误，禁止臆造表单字段。
2. **再跑规则脚本**（对工具返回的 `detail`）：
   `python scripts/run_travel_rule_checks.py '<detail-json>'`
   （或 stdin 喂入）。脚本在本技能包 `scripts/` 下；用 Bash/`exec_command` 执行（Agent 须已挂载命令执行工具）。
3. 只采信脚本 stdout 的 JSON。`rule_checks` 中 7 项 rule 以脚本为准；**禁止**自行编造或改写 rule 项。
4. `ok=false`（取数或脚本）时不得假装已跑完规则。
5. 仅对脚本返回的 `llm_check_ids` 做语义判定（默认含 `purpose_quality`；含 `prior_reject` 且为 fail 时另含 `reject_addressed`）。
6. 将脚本 `rule_checks` 与语义 checks 合并为完整结论卡；**禁止**发明目录外 check id。

## 语义检查项

下列 id **只能**由模型判定（其余必须来自脚本 `rule_checks`）：

- `purpose_quality` — 事由是否说清
- `reject_addressed` — 退回是否已回应（仅当脚本列入 `llm_check_ids` 时）

## 参考

- `references/check-catalog.md` — 固定 7 rule + 2 语义检查 id 与标题
- `scripts/run_travel_rule_checks.py` — 确定性规则检查入口
- 取数工具 `get_weaver_workflow_detail` — 泛微任意流程详情（不限出差）
