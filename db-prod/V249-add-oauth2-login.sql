-- =============================================================================
-- V249: OAuth2 登录方式与身份绑定表（MySQL）
--
-- 与 PostgreSQL db-prod-pg/V147-add-oauth2-login.sql 一一对应。
-- 配置键全部归入 login 分组；oauth2_client_secret 仅存密文（应用层写入时加密），
-- 迁移中的默认值为空，不预置任何密钥。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `ai_agent_oauth2_bindings` (
  `id`            BIGINT       NOT NULL AUTO_INCREMENT,
  `user_id`       BIGINT       NOT NULL COMMENT '绑定到的平台用户 ID（ai_agent_users.id）',
  `provider`      VARCHAR(64)  CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT '授权端点规范化后的 SHA-256 前 32 位',
  `subject`       VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT 'IdP 返回的唯一身份标识（sub），区分大小写',
  `created_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `last_login_at` DATETIME     NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_oauth2_binding_provider_subject` (`provider`, `subject`),
  KEY `ix_ai_agent_oauth2_bindings_user_id` (`user_id`),
  CONSTRAINT `fk_oauth2_binding_user` FOREIGN KEY (`user_id`) REFERENCES `ai_agent_users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OAuth2 登录身份绑定';

INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
('oauth2_enabled', 'false', '是否启用 OAuth2 登录（授权码 + PKCE，单个提供方）', 'login', 0),
('oauth2_authorization_endpoint', '', 'OAuth2 授权端点 URL（http/https）', 'login', 0),
('oauth2_token_endpoint', '', 'OAuth2 Token 端点 URL（服务端换取 access token）', 'login', 0),
('oauth2_userinfo_endpoint', '', 'OAuth2 UserInfo JSON 端点 URL（读取用户身份）', 'login', 0),
('oauth2_client_id', '', 'OAuth2 Client ID', 'login', 0),
('oauth2_client_secret', '', 'OAuth2 Client Secret（服务端加密保存，不回显完整值）', 'login', 1),
('oauth2_scopes', 'profile email', '请求的 scope，多个用空格分隔', 'login', 0),
('oauth2_identity_claim', 'sub', 'UserInfo 中作为唯一身份标识的字段路径（默认 sub）', 'login', 0),
('oauth2_login_claim', 'preferred_username', '首次登录匹配平台 user_name 的字段路径（默认 preferred_username）', 'login', 0),
('oauth2_name_claim', 'name', 'UserInfo 中作为显示名的字段路径（默认 name）', 'login', 0),
('oauth2_email_claim', 'email', 'UserInfo 中作为邮箱的字段路径（默认 email）', 'login', 0),
('oauth2_email_verified_claim', '', 'UserInfo 中邮箱验证标志的字段路径（留空按邮箱字段自动推导）', 'login', 0),
('oauth2_auto_provision', 'false', '首次登录时是否自动创建平台账号（默认关闭，仅允许已开通账号）', 'login', 0),
('oauth2_default_business_roles', '[]', '自动建号时分配的默认业务角色 ID（JSON 数组）', 'login', 0),
('oauth2_initial_status', 'enabled', '自动建号后的初始状态（enabled 或 disabled）', 'login', 0);
