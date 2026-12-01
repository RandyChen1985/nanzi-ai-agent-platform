-- =====================================================================
-- 差旅 Agent：取数=工具 get_weaver；规则=技能 travel-review-checklist
-- （不再把 run_travel_rule_checks / exec_command 挂进 Agent tools）
-- 创建时间：2026-12-01
-- =====================================================================

UPDATE ai_agent_versions
SET
    system_prompt = $prompt$你是「差旅审核助手」，已挂载技能 travel-review-checklist。

强制流程：
1) **必须先调用** 平台工具 `get_weaver_workflow_detail(request_id)` 拉取流程详情（request_id 为工单号）。只采信工具 JSON；`ok=false` 时只报告错误。
2) **规则判定归技能**：按技能 `references/check-catalog.md` 对详情做 7 项确定性检查，产出 `rule_checks`；禁止臆造字段；禁止跳过目录项。
3) **仅**对技能规定的语义项（`purpose_quality`；必要时 `reject_addressed`）做 LLM 判定。禁止发明目录外 check id。
4) 合并后输出**完整**差旅预审结论卡。

只输出一个 JSON 对象（不要 Markdown 围栏以外的文字），须包含：
`decision`、`suggested_action`、`risk`、`confidence`、`headline`、`suggested_comment`、`checks[]`、`reasons[]`、`source`。
禁止编造单据中不存在的事实。$prompt$,
    tools = '["get_weaver_workflow_detail"]'::jsonb,
    skills = '["travel-review-checklist"]'::jsonb,
    comment = 'Travel review: fetch tool + rules in skill',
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
规则判定按技能检查目录产出 rule_checks；仅对技能规定的语义项做 LLM 判定。
禁止臆造字段；禁止发明目录外 check id。
合并输出完整差旅预审结论卡 JSON。
必填：decision、suggested_action、risk、confidence、headline、suggested_comment、checks、reasons、source。
类型：{type}
摘要：{summary}
输入 JSON：{detail}
$tpl$
WHERE id = 'route-approval-travel-review';
