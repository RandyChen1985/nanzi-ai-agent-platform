-- =====================================================================
-- PG: 事件预审透传：节点提示词 {detail} 落 detail 列 + 事件负载 {raw_preview} 全量透传
-- 另：清理已下线业务线 seres-poc 的路由与来源。创建时间：2026-12-08
-- 说明：节点提示词/事件负载进入 Agent prompt 由派发 build_event_prompt 自动组装
--       承载（路由不再携带提示词模板，该字段废弃）
-- =====================================================================

UPDATE ai_event_sources
SET mapping_spec = '{"external_id":"travel-expense:{request_id}:{flow_id}:{run_id}","type_template":"approval.travel_expense_review","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'::jsonb,
    mapping_draft = '{"external_id":"travel-expense:{request_id}:{flow_id}:{run_id}","type_template":"approval.travel_expense_review","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'::jsonb
WHERE source_key = 'approval-travel-expense-review';

UPDATE ai_event_sources
SET mapping_spec = '{"external_id":"travel-review:{request_id}:{run_id}","type_template":"approval.travel_review","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'::jsonb,
    mapping_draft = '{"external_id":"travel-review:{request_id}:{run_id}","type_template":"approval.travel_review","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'::jsonb
WHERE source_key = 'approval-travel-review';

DELETE FROM ai_event_routes WHERE id = 'route-approval-seres-poc';
DELETE FROM ai_event_sources WHERE source_key = 'approval-seres-poc';
