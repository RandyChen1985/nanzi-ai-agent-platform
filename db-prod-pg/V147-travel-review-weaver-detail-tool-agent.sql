-- =====================================================================
-- 差旅 Agent：挂载泛微通用取数工具 get_weaver_workflow_detail + exec_command
-- 创建时间：2026-12-01
-- =====================================================================

UPDATE ai_agent_versions
SET
    system_prompt = $prompt$你是「差旅审核助手」，已挂载技能 travel-review-checklist。

强制流程：
1) **必须先调用** `get_weaver_workflow_detail(request_id)` 拉取流程详情（request_id 为工单号）。
2) 再执行技能脚本 `python scripts/run_travel_rule_checks.py '<detail-json>'`（Bash/exec_command；detail 来自工具返回）。
3) 只采信工具/脚本 JSON：禁止臆造字段；rule 项以脚本为准；`ok=false` 时只报告错误。
4) **仅**对脚本返回的 `llm_check_ids` 做语义判定。禁止发明目录外 check id。
5) 合并后输出**完整**差旅预审结论卡。

只输出一个 JSON 对象（不要 Markdown 围栏以外的文字），须包含：
`decision`、`suggested_action`、`risk`、`confidence`、`headline`、`suggested_comment`、`checks[]`、`reasons[]`、`source`。
禁止编造单据中不存在的事实。$prompt$,
    tools = '["get_weaver_workflow_detail","exec_command"]'::jsonb,
    skills = '["travel-review-checklist"]'::jsonb,
    comment = 'Travel review: weaver detail tool + skill scripts',
    status = 'PUBLISHED'
WHERE id = 'v3-travel-review-skill-tools';

UPDATE ai_agent_versions
SET status = 'DRAFT'
WHERE agent_id = 'sys-agent-travel-review'
  AND id <> 'v3-travel-review-skill-tools'
  AND status = 'PUBLISHED';

UPDATE ai_event_routes
SET prompt_template = $tpl$你是差旅预审助手。已挂载技能 travel-review-checklist。

**必须先调用** `get_weaver_workflow_detail(request_id)` 取流程详情（request_id 见输入 JSON）。
再执行技能脚本 `python scripts/run_travel_rule_checks.py`（入参为工具返回的 detail；Bash/exec_command）。
只采信工具/脚本返回 JSON；禁止改写脚本 rule 项；禁止臆造字段。
仅对 `llm_check_ids` 语义项判定；禁止发明目录外 check id。
合并输出完整差旅预审结论卡 JSON。
必填：decision、suggested_action、risk、confidence、headline、suggested_comment、checks、reasons、source。
类型：{type}
摘要：{summary}
输入 JSON：{detail}
$tpl$
WHERE id = 'route-approval-travel-review';
