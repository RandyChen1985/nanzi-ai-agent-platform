-- =====================================================================
-- 种子：赛力斯POC Agent + 事件来源/路由（摘要优先；两条请示流程共用）
-- 技能：seres-poc；工具：仅 get_weaver_workflow_detail（样例单读技能 MD）
-- =====================================================================

INSERT INTO ai_agents (
    id, name, display_name, description, capabilities, agent_type,
    is_system, is_enabled, sort_order
) VALUES (
    'sys-agent-seres-poc',
    'seres-poc',
    '赛力斯POC',
    '赛力斯 OA 智能审批 POC：商务定点请示 + 请示/报告（通用版）。读单后产出 AI 摘要与结论/依据/风险/建议动作；只建议，不自动提交。',
    '["approval","seres_poc","request_report"]'::jsonb,
    'GENERAL',
    true,
    true,
    87
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO ai_agent_versions (
    id, agent_id, version_number, model_name, temperature,
    system_prompt, tools, skills_custom, skills, status, comment
)
SELECT
    'v1-seres-poc',
    'sys-agent-seres-poc',
    1,
    COALESCE(
        (SELECT model_name FROM ai_agent_versions WHERE agent_id = 'sys-agent-travel-review' AND status = 'PUBLISHED' ORDER BY version_number DESC LIMIT 1),
        (SELECT model_name FROM ai_agent_versions WHERE agent_id = 'sys-agent-chat' AND status = 'PUBLISHED' ORDER BY version_number DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.2,
    $prompt$你是「赛力斯POC」助手，已挂载技能 seres-poc。

覆盖两条流程：
- 商务定点请示报告（workflowId=100003460000595896）
- 请示/报告（通用版）（workflowId=100003460000213896）

强制流程：
1) 若 request_id 在技能 references/demo-cases.md 样例表中：打开该 MD，使用对应 detail JSON，不要调用取数工具。
2) 否则调用 get_weaver_workflow_detail(request_id)；ok=false 时只报告错误。
3) 按技能写出 ai_summary（快速扫单）与四段式 suggested_comment（结论/依据/风险提示/建议动作）。
4) 只输出一个结论卡 JSON，不要 Markdown 围栏以外的文字。

必填：decision、suggested_action、risk、confidence、headline、ai_summary、suggested_comment、reasons、source（request_id、workflow_id）。
禁止编造单据外事实；禁止引用未提供的价格基线/合同条款编号；禁止自动提交。$prompt$,
    '["get_weaver_workflow_detail"]'::jsonb,
    false,
    '["seres-poc"]'::jsonb,
    'PUBLISHED',
    'Seres POC: summary-first, two request workflows'
WHERE NOT EXISTS (
    SELECT 1 FROM ai_agent_versions v WHERE v.id = 'v1-seres-poc'
);

UPDATE ai_agent_versions
SET status = 'DRAFT'
WHERE agent_id = 'sys-agent-seres-poc'
  AND id <> 'v1-seres-poc'
  AND status = 'PUBLISHED';

INSERT INTO ai_event_sources (
    id,
    source_key,
    name,
    description,
    enabled,
    verify_header,
    verify_prefix,
    secret_ref,
    mapping_spec,
    mapping_draft,
    owner_user_id
) VALUES (
    'src-approval-seres-poc',
    'approval-seres-poc',
    '赛力斯POC',
    '赛力斯 POC 内部入站：商务定点 + 通用请示。样例单读技能 MD；真单再走泛微取数。',
    TRUE,
    'x-signature',
    NULL,
    NULL,
    '{"external_id":"$.request_id","type_template":"approval.seres_poc","subject":"$.request_id","summary":"$.summary"}'::jsonb,
    '{"external_id":"$.request_id","type_template":"approval.seres_poc","subject":"$.request_id","summary":"$.summary"}'::jsonb,
    NULL
)
ON CONFLICT (source_key) DO UPDATE SET
    name = EXCLUDED.name,
    description = EXCLUDED.description,
    enabled = TRUE,
    mapping_spec = COALESCE(ai_event_sources.mapping_spec, EXCLUDED.mapping_spec),
    mapping_draft = COALESCE(ai_event_sources.mapping_draft, EXCLUDED.mapping_draft);

INSERT INTO ai_event_routes (
    id,
    source_key,
    type_pattern,
    dispatch_mode,
    target_agent_id,
    priority,
    enabled,
    prompt_template
)
SELECT
    'route-approval-seres-poc',
    'approval-seres-poc',
    'approval.seres_poc',
    'direct',
    'sys-agent-seres-poc',
    10,
    TRUE,
    $tpl$你是「赛力斯POC」助手。已挂载技能 seres-poc。

覆盖商务定点请示与请示/报告（通用版）。
若外部单号/request_id 在技能 demo-cases 样例表中：读 references/demo-cases.md 对应 detail，不要调 get_weaver_workflow_detail。
否则调用 get_weaver_workflow_detail(request_id)。
按技能输出完整结论卡 JSON（含 ai_summary 与四段式 suggested_comment）。
必填：decision、suggested_action、risk、confidence、headline、ai_summary、suggested_comment、reasons、source。
类型：{type}
外部单号：{external_id}
摘要：{summary}
$tpl$
WHERE NOT EXISTS (
    SELECT 1 FROM ai_event_routes r WHERE r.id = 'route-approval-seres-poc'
);
