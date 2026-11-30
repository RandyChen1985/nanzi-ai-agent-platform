-- =====================================================================
-- 种子：差旅审核事件来源 + 路由（approval-travel-review → sys-agent-travel-review）
-- 创建时间：2026-11-26
-- 依赖：V125 事件三表、V127 verify_prefix、V128 owner_user_id、V140 差旅审核 Agent
-- 幂等：来源按 source_key upsert；路由按固定 id 不存在才插入
-- owner_user_id 留空，由试跑时写入第一个有效用户（事件派发拒绝 0 / 空身份）
-- =====================================================================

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
    'src-approval-travel-review',
    'approval-travel-review',
    '差旅审核',
    '智能审批中心内部入站：出差申请预审。不走外部 HMAC；派发身份在试跑时写入 owner_user_id。',
    TRUE,
    'x-signature',
    NULL,
    NULL,
    NULL,
    NULL,
    NULL
)
ON CONFLICT (source_key) DO UPDATE SET
    name = EXCLUDED.name,
    description = EXCLUDED.description,
    enabled = TRUE;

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
    'route-approval-travel-review',
    'approval-travel-review',
    'approval.travel_review',
    'direct',
    'sys-agent-travel-review',
    10,
    TRUE,
    '请审核这条出差申请，只输出一个 JSON 对象（v0.1 结论卡），不要 Markdown 围栏以外的文字。' || E'\n' || '类型：{type}' || E'\n' || '摘要：{summary}' || E'\n' || '详情：{detail}'
WHERE NOT EXISTS (
    SELECT 1 FROM ai_event_routes r WHERE r.id = 'route-approval-travel-review'
);
