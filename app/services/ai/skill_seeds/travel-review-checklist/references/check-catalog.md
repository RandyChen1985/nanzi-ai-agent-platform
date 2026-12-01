# 差旅预审固定检查目录

与 `app/services/approval/travel_review.py` 中 `CHECK_TITLES` 对齐。

- **取数**：平台工具 `get_weaver_workflow_detail(request_id)`  
- **规则（本技能脚本）**：下列 7 项由 `scripts/run_travel_rule_checks.py` 产出  
- **语义（本技能）**：下列 2 项由模型按技能正文判定  

## Rule（技能脚本）

| id | 标题 | 判定要点 |
| --- | --- | --- |
| `form_is_travel` | 是否出差单 | 流程/表单是否出差申请 |
| `prior_reject` | 历史退回/驳回 | 审批轨迹是否有退回/驳回 |
| `purpose_present` | 出差说明非空 | 事由/说明字段非空 |
| `itinerary_present` | 出差明细齐全 | 行程明细具备关键字段 |
| `date_consistency` | 天数与起止一致 | 出发/返回与天数一致 |
| `project_meta` | 项目出差元数据 | 项目出差时元数据完整 |
| `attachment_hint` | 附件提示 | 是否提示关注附件 |

## 语义（LLM，本技能）

| id | 标题 |
| --- | --- |
| `purpose_quality` | 事由是否说清 |
| `reject_addressed` | 退回是否已回应 |
