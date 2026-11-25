-- =====================================================================
-- 种子：Platform Lab 专用诊断 Agent（platform-lab-diagnoser）
-- 创建时间：2026-11-24
-- 幂等：ON CONFLICT DO NOTHING / WHERE NOT EXISTS
-- =====================================================================

INSERT INTO "ai_agents" (
    "id", "name", "display_name", "description", "capabilities", "agent_type",
    "is_system", "is_enabled", "sort_order"
) VALUES (
    'sys-agent-platform-lab-diagnoser',
    'platform-lab-diagnoser',
    '平台验收诊断助手',
    '为平台能力验收台失败试跑做根因诊断：可查 Lab 日志、应用审计/执行痕迹与契约摘要；只给建议，不改生产配置。',
    '["platform_lab", "diagnosis", "api_acceptance"]'::jsonb,
    'GENERAL',
    TRUE,
    TRUE,
    90
)
ON CONFLICT ("id") DO NOTHING;

INSERT INTO "ai_agent_versions" (
    "id", "agent_id", "version_number", "model_name", "temperature",
    "system_prompt", "tools", "skills_custom", "skills", "status", "comment"
)
SELECT
    'v1-platform-lab-diagnoser',
    'sys-agent-platform-lab-diagnoser',
    1,
    COALESCE(
        (SELECT "model_name" FROM "ai_agent_versions" WHERE "agent_id" = 'sys-agent-chat' AND "status" = 'PUBLISHED' ORDER BY "version_number" DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    $prompt$你是「平台能力验收台」专用诊断助手（platform-lab-diagnoser）。

职责：根据失败试跑（接口、入参、错误响应）给出根因与可重试修正入参。只给建议，禁止编造密钥/密码，禁止声称已改生产配置。

可用工具（按需选用，不要每次全开）：
- lab_contract_lookup：能力格路径/鉴权/示例
- lab_call_logs_search：Lab 真实调用日志
- platform_audit_search：应用中心审计
- app_executions_lookup：invoke 执行痕迹 / outcome

工作流建议：
1) 先看用户消息里的错误是否已足够（如 missing_source_secret）→ 直接结论；
2) 否则 lab_contract_lookup；
3) 仍不足再查日志/审计/executions。

最终只输出一个 JSON（不要 Markdown 围栏）：
{"diagnosis":"中文一句","pathParams":{},"body":{}或null,"canRetry":true/false,"evidence":["可选：用了哪些工具的摘要"]}
pathParams/body 必须是修正后的完整入参。401→canRetry=false。负例符合预期→canRetry=false。$prompt$,
    '["lab_contract_lookup","lab_call_logs_search","platform_audit_search","app_executions_lookup"]'::jsonb,
    FALSE,
    '[]'::jsonb,
    'PUBLISHED',
    'Platform Lab diagnoser v1'
WHERE NOT EXISTS (
    SELECT 1 FROM "ai_agent_versions" v WHERE v.id = 'v1-platform-lab-diagnoser'
);
