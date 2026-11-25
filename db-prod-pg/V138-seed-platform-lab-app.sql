-- =====================================================================
-- 登记独立应用「平台能力验收台」(platform-lab) 为外链 + SSO
-- 创建时间：2026-11-24
-- 注意事项：本脚本仅由 Agent 生成；请用户/运维手工导入。幂等：WHERE NOT EXISTS。
-- Lab 是独立应用，仅通过应用中心入口与主平台交接身份（ticket）。
-- external_url 默认本机开发地址；部署时请改为实际 Lab 入口。
-- =====================================================================

INSERT INTO "ai_app_catalog"
    ("app_id", "name", "description", "full_description", "category", "keywords_json", "capabilities_json",
     "path", "icon", "tone", "publisher", "permissions_hint",
     "listing_status", "runtime_enabled", "bound_agent_id", "sort_order",
     "app_type", "external_url", "bound_event_topics", "api_key_enabled", "invoke_timeout_seconds",
     "open_mode", "visibility_mode", "visibility_scope", "sso_enabled", "version_label")
SELECT
    'platform-lab',
    '平台能力验收台',
    '矩阵试跑 · 跨域剧本 · 缺口可见 —— 验收平台能力 API',
    '独立 Vite 应用，挂在应用中心为外链入口。打开时签发一次性 ticket，Lab 侧换票升门户会话后试跑真实 API。业务调用日志落 Lab 自有 MySQL，不写主平台库。',
    '平台工程',
    CAST('["验收","Lab","矩阵","剧本","SSO","外链"]' AS jsonb),
    CAST('["Agent","事件","API"]' AS jsonb),
    '/dashboard/apps/platform-lab',
    'tools',
    'slate',
    '平台内置',
    '管理员可用；打开后经 ticket SSO 进入 Lab，无需二次密码登录。',
    'published',
    TRUE,
    NULL,
    5,
    'external',
    'http://localhost:5174/lab',
    NULL,
    FALSE,
    25,
    'tab',
    'all',
    NULL,
    TRUE,
    'v0.1.0'
WHERE NOT EXISTS (
    SELECT 1 FROM "ai_app_catalog" c WHERE c.app_id = 'platform-lab'
);

-- 若已存在则纠正为外链 SSO 形态（便于迭代重跑）
UPDATE "ai_app_catalog"
SET
    "name" = '平台能力验收台',
    "description" = '矩阵试跑 · 跨域剧本 · 缺口可见 —— 验收平台能力 API',
    "full_description" = '独立 Vite 应用，挂在应用中心为外链入口。打开时签发一次性 ticket，Lab 侧换票升门户会话后试跑真实 API。业务调用日志落 Lab 自有 MySQL，不写主平台库。',
    "category" = '平台工程',
    "keywords_json" = CAST('["验收","Lab","矩阵","剧本","SSO","外链"]' AS jsonb),
    "capabilities_json" = CAST('["Agent","事件","API"]' AS jsonb),
    "path" = '/dashboard/apps/platform-lab',
    "icon" = 'tools',
    "tone" = 'slate',
    "publisher" = '平台内置',
    "permissions_hint" = '管理员可用；打开后经 ticket SSO 进入 Lab，无需二次密码登录。',
    "listing_status" = 'published',
    "runtime_enabled" = TRUE,
    "sort_order" = 5,
    "app_type" = 'external',
    "external_url" = COALESCE(NULLIF(TRIM("external_url"), ''), 'http://localhost:5174/lab'),
    "open_mode" = 'tab',
    "visibility_mode" = 'all',
    "sso_enabled" = TRUE,
    "version_label" = COALESCE("version_label", 'v0.1.0'),
    "updated_at" = CURRENT_TIMESTAMP
WHERE "app_id" = 'platform-lab';
