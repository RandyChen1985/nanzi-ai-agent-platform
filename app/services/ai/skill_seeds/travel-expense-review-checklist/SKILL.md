---
name: travel-expense-review-checklist
description: Use when 预审差旅报销、approval.travel_expense_review 入站、workflowId=-801、费控 flowId/KSCCL 取数结论卡，或用户提到差旅报销审核、费用报销预审场景。
enabled: true
group: 审批
---

# 差旅报销预审检查清单

对齐 Mozi Skill **`kingcloud-travel-review`**：**脚本优先**，模型只做脚本列出的语义项。

## 何时使用

差旅报销（费控，`workflow_id=-801`）预审、事件入站、需产出与出差申请同构结论卡时启用。

## 强制流程

1. **先取数（工具只做数据对接）**：`run_named_sql_query(package="kingcloud-travel-expense", query="travel_claim", params='{"flow_id":"<费控flowId或KSCCL>"}')`  
   - `flowId` 为字符串（费控请求 ID / KSCCL），勿与 Portal `requestId` 混用。  
   - 完整取数在返回的 `meta.script_input_path`（会话相对路径）；工具**不执行规则**。
2. **再跑规则脚本（规则只在 scripts）**：Bash / `exec_command` **只执行这一行短命令**  
   `python scripts/run_travel_expense_rule_checks.py <meta.script_input_path>`  
   禁止把 JSON / 脚本源码粘进命令；禁止反复试错 Bash；不要手写检查逻辑。  
   脚本含 Mozi 口径 B02/B04/B05/B06/B07（含境外日均汇率、火车查重）。
3. **只采信**脚本 stdout：  
   - `rule_checks`：全量明细，**禁止改写**（含 `id` / `item_label` / `category` / `note`），供排查。  
   - **`display_checks` / `summary.items`**：按审核依据归类后的财务清单，**结论卡 `checks[]` 必须用这份**，不要把 `rule_checks` 平铺进卡。  
   - `ok=false` 可出 degraded 卡但 checks 非空。  
   - `note` 须是完整中文明细句；模型不得把 `engine=rule` 拼进 note。
4. **仅对** `llm_check_ids` 做语义判定（当前默认仅 `purpose_quality`；该项也须带 `item_label`），追加到 `display_checks` 之后。
5. 汇总：以 `summary.verdict` 为准；无 summary 时：rule fail→红/不通过；无 fail 有 warn→黄/需关注；全 pass→绿/通过。
6. 合并输出完整结论卡；字段与出差预审同构。详细展示见 `references/output-contract.md`。

## 财务清单归类（display_checks）

| 审核依据 | 来源 | 说明 |
| :--- | :--- | :--- |
| 行程日期 | B02 | 实际行程 vs 申请 |
| 住宿费 | B05 | 品目 / 晚数 / 总额扣减 |
| 火车票 / 飞机 | B04 | 查重、席别、机票白名单 |
| 金额与发票 | B07 | 覆盖核对 + 整单金额对齐（多笔合并一行） |
| 境外餐标 / 其他类型 | B06 | 有申报才出现 |
| 出差事由 | purpose_quality（模型） | 仅 `llm_check_ids` 列出时 |
| 取数完整 | N1 | **默认隐藏**；flow_id / 主表 / 费用明细异常时才收成一行 |

收款信息不单独展示。明细仍在 `rule_checks`，不进财务平铺卡。

## 结论卡必填

`decision`、`suggested_action`、`risk`、`confidence`、`headline`、`suggested_comment`、`checks[]`、`reasons[]`、`source`（`request_id` Portal + `flow_id` + `workflow_id`）。

`checks[]` = 脚本 `display_checks` + 模型对 `llm_check_ids` 的补充；每项至少：`id`、`item_label`（审核依据中文名）、`result`、`note`。

映射：通过 → green/approve；需关注 → yellow/return；不通过 → red/reject|return。

## 参考（自 Mozi 包同步）

- `references/check-catalog.md`
- `references/business-rules.md` / `fee-categories.md` / `invoice-review-rules.md` / `whole-claim-pass.md` / `output-contract.md`
- `references/travel-whitelist.json` / `overseas-daily-cap.json`
- `scripts/run_travel_expense_rule_checks.py`
