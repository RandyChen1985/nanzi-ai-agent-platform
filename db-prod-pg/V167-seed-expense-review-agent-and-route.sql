-- =====================================================================
-- PG: 种子：费用报销审核智能体 + 路由（事件来源沿用事件中心 ravel-expense-reimbursement）
-- 创建时间：2026-12-08；幂等
-- 说明：agent 系统提示词只留「任务说明」，结论卡字段/枚举/结构的唯一契约在技能
--       references/output-contract.md；路由不再携带提示词模板（已废弃，事件上下文
--       由派发 build_event_prompt 自动组装）
-- =====================================================================

INSERT INTO ai_agents (
    id, name, display_name, description, capabilities, agent_type,
    is_system, is_enabled, sort_order
) VALUES (
    'sys-agent-expense-review',
    'expense-review',
    '费用报销审核',
    '智能审批中心：费用报销（KSCBX 单据）产出固定格式的 Markdown AI 总结；只建议，不自动提交。',
    '["approval","expense_review"]'::jsonb,
    'GENERAL', TRUE, TRUE, 87
)
ON CONFLICT (id) DO UPDATE SET display_name = EXCLUDED.display_name, description = EXCLUDED.description, is_enabled = TRUE;

INSERT INTO ai_agent_versions (
    id, agent_id, version_number, model_name, temperature,
    system_prompt, tools, skills_custom, skills, status, comment
)
SELECT
    'v1-expense-review', 'sys-agent-expense-review', 1,
    COALESCE(
        (SELECT model_name FROM ai_agent_versions WHERE agent_id = 'sys-agent-travel-expense-review' AND status = 'PUBLISHED' ORDER BY version_number DESC LIMIT 1),
        (SELECT model_name FROM ai_agent_versions WHERE agent_id = 'sys-agent-chat' AND status = 'PUBLISHED' ORDER BY version_number DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    '你是「费用报销审核助手」，技能 expense-review-checklist。

强制流程：
1) **先** get_ecology10_expense_detail(request_id="<E10流程数字ID>")；request_id 是 19 位纯数字（摘要 request= 后的数字或事件负载 request_id），**不要**传 KSC 单号（flow= 后 KSCBX/KSCCL 开头的单据编号）。userid 参数直接传事件中的用户 ID（外部调用必传）。以工具返回为准，禁止臆造。
2) AI总结 的 Markdown 格式**严格按技能** references/output-contract.md（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。
3) **立刻**只输出一个结论卡 JSON（不要 Markdown 围栏以外的文字）；禁止编造；禁止自动提交。结论卡的字段、枚举与结构**严格按技能** references/output-contract.md（唯一契约）。',
    '["get_ecology10_expense_detail"]'::jsonb, false, '["expense-review-checklist"]'::jsonb,
    'PUBLISHED', 'Expense review: E10 workflow detail + Markdown AI summary'
ON CONFLICT (id) DO UPDATE SET system_prompt = EXCLUDED.system_prompt, tools = EXCLUDED.tools, skills = EXCLUDED.skills, status = 'PUBLISHED';

UPDATE ai_event_sources
SET mapping_spec = '{"external_id":"expense-review:{request_id}:{flow_id}:{run_id}","type_template":"费用报销审核","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'::jsonb,
    mapping_draft = '{"external_id":"expense-review:{request_id}:{flow_id}:{run_id}","type_template":"费用报销审核","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'::jsonb
WHERE source_key = 'ravel-expense-reimbursement';

INSERT INTO ai_event_routes (
    id, source_key, type_pattern, dispatch_mode, target_agent_id,
    priority, enabled
)
SELECT
    'route-ravel-expense-reimbursement', 'ravel-expense-reimbursement', '费用报销审核',
    'direct', 'sys-agent-expense-review', 10, TRUE
ON CONFLICT (id) DO UPDATE SET target_agent_id = EXCLUDED.target_agent_id;
