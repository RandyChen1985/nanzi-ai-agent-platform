-- =============================================================================
-- V147: OAuth2 登录方式与身份绑定表（PostgreSQL）
--
-- 与 MySQL db-prod/V249-add-oauth2-login.sql 一一对应。
-- 配置键全部归入 login 分组；oauth2_client_secret 仅存密文（应用层写入时加密），
-- 迁移中的默认值为空，不预置任何密钥。
-- =============================================================================

CREATE TABLE IF NOT EXISTS "ai_agent_oauth2_bindings" (
  "id"            BIGSERIAL    PRIMARY KEY,
  "user_id"       BIGINT       NOT NULL REFERENCES "ai_agent_users" ("id") ON DELETE CASCADE,
  "provider"      VARCHAR(64)  NOT NULL,
  "subject"       VARCHAR(255) NOT NULL,
  "created_at"    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "last_login_at" TIMESTAMP    NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS "ux_oauth2_binding_provider_subject"
  ON "ai_agent_oauth2_bindings" ("provider", "subject");
CREATE INDEX IF NOT EXISTS "ix_ai_agent_oauth2_bindings_user_id"
  ON "ai_agent_oauth2_bindings" ("user_id");

COMMENT ON TABLE "ai_agent_oauth2_bindings" IS 'OAuth2 登录身份绑定';
COMMENT ON COLUMN "ai_agent_oauth2_bindings"."provider" IS '授权端点规范化后的 SHA-256 前 32 位';
COMMENT ON COLUMN "ai_agent_oauth2_bindings"."subject" IS 'IdP 返回的唯一身份标识（sub），区分大小写';

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
('oauth2_enabled', 'false', '是否启用 OAuth2 登录（授权码 + PKCE，单个提供方）', 'login', FALSE),
('oauth2_authorization_endpoint', '', 'OAuth2 授权端点 URL（http/https）', 'login', FALSE),
('oauth2_token_endpoint', '', 'OAuth2 Token 端点 URL（服务端换取 access token）', 'login', FALSE),
('oauth2_userinfo_endpoint', '', 'OAuth2 UserInfo JSON 端点 URL（读取用户身份）', 'login', FALSE),
('oauth2_client_id', '', 'OAuth2 Client ID', 'login', FALSE),
('oauth2_client_secret', '', 'OAuth2 Client Secret（服务端加密保存，不回显完整值）', 'login', TRUE),
('oauth2_scopes', 'profile email', '请求的 scope，多个用空格分隔', 'login', FALSE),
('oauth2_identity_claim', 'sub', 'UserInfo 中作为唯一身份标识的字段路径（默认 sub）', 'login', FALSE),
('oauth2_login_claim', 'preferred_username', '首次登录匹配平台 user_name 的字段路径（默认 preferred_username）', 'login', FALSE),
('oauth2_name_claim', 'name', 'UserInfo 中作为显示名的字段路径（默认 name）', 'login', FALSE),
('oauth2_email_claim', 'email', 'UserInfo 中作为邮箱的字段路径（默认 email）', 'login', FALSE),
('oauth2_email_verified_claim', '', 'UserInfo 中邮箱验证标志的字段路径（留空按邮箱字段自动推导）', 'login', FALSE),
('oauth2_auto_provision', 'false', '首次登录时是否自动创建平台账号（默认关闭，仅允许已开通账号）', 'login', FALSE),
('oauth2_default_business_roles', '[]', '自动建号时分配的默认业务角色 ID（JSON 数组）', 'login', FALSE),
('oauth2_initial_status', 'enabled', '自动建号后的初始状态（enabled 或 disabled）', 'login', FALSE)
ON CONFLICT ("key") DO NOTHING;
