-- =====================================================================
-- 差旅 Agent：取数=get_weaver；规则=技能脚本 + exec_command
-- （规则不挂成业务工具 run_travel_rule_checks；须能执行技能 scripts/）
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
    comment = 'Travel review: weaver fetch + skill scripts via exec_command',
    status = 'PUBLISHED'
WHERE id = 'v3-travel-review-skill-tools';

UPDATE ai_agent_versions
SET status = 'DRAFT'
WHERE agent_id = 'sys-agent-travel-review'
  AND id <> 'v3-travel-review-skill-tools'
  AND status = 'PUBLISHED';

UPDATE ai_event_routes
SET prompt_template = $tpl$你是差旅预审助手。已挂载技能 travel-review-checklist。

**必须先调用** 平台工具 `get_weaver_workflow_detail(request_id)` 取流程详情；request_id 见外部单号（去掉 `travel-review:` 前缀）或摘要中的 request=。
**再执行**技能脚本 `python scripts/run_travel_rule_checks.py`（入参为工具返回的 detail；用 Bash/exec_command）。只采信脚本 `rule_checks` 与 `llm_check_ids`；禁止改写 rule 项。
仅对 `llm_check_ids` 语义项判定；禁止发明固定目录外的 check id。
合并后输出完整差旅预审结论卡 JSON（不要 Markdown 围栏以外的文字）。
必填：decision、suggested_action、risk、confidence、headline、suggested_comment、checks、reasons、source。
类型：{type}
外部单号：{external_id}
摘要：{summary}
$tpl$
WHERE id = 'route-approval-travel-review';
