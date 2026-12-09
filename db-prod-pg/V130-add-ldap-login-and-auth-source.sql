-- V130: LDAP/AD 目录登录接入（PostgreSQL）
--
-- 与 MySQL V232 一一对应：列名、索引名、15 个配置键必须逐项一致。
-- 同样只加列/建表/改 category，不刷历史数据。

-- ---------------------------------------------------------------- 1. 账号来源

ALTER TABLE ai_agent_users
  ADD COLUMN IF NOT EXISTS auth_source VARCHAR(16) NOT NULL DEFAULT 'local';

COMMENT ON COLUMN ai_agent_users.auth_source IS
  '账号来源: local=平台本地, ldap=目录同步/自动建号, sso=SSO同步';

CREATE INDEX IF NOT EXISTS idx_ai_agent_users_auth_source
  ON ai_agent_users (auth_source);

-- ---------------------------------------------------------------- 2. 登录日志

CREATE TABLE IF NOT EXISTS ai_agent_login_logs (
  id          BIGSERIAL    PRIMARY KEY,
  user_id     INTEGER      NULL,
  user_name   VARCHAR(64)  NOT NULL,
  auth_method VARCHAR(16)  NOT NULL,
  login_type  VARCHAR(16)  NULL,
  success     SMALLINT     NOT NULL,
  reason      VARCHAR(48)  NULL,
  client_ip   VARCHAR(50)  NULL,
  user_agent  VARCHAR(255) NULL,
  detail      VARCHAR(500) NULL,
  created_at  TIMESTAMP    NOT NULL
);

COMMENT ON TABLE ai_agent_login_logs IS '登录日志（所有方式、成功与失败一律记录）';
COMMENT ON COLUMN ai_agent_login_logs.auth_method IS 'local/sso/ldap/apikey';
COMMENT ON COLUMN ai_agent_login_logs.reason IS '失败原因码，成功为 NULL';

CREATE INDEX IF NOT EXISTS idx_login_logs_created ON ai_agent_login_logs (created_at);
CREATE INDEX IF NOT EXISTS idx_login_logs_user ON ai_agent_login_logs (user_name);
CREATE INDEX IF NOT EXISTS idx_login_logs_method ON ai_agent_login_logs (auth_method);
CREATE INDEX IF NOT EXISTS idx_login_logs_success ON ai_agent_login_logs (success);

-- ---------------------------------------------------------------- 3. 配置归组

UPDATE "system_configs" SET "category" = 'login'
 WHERE "key" IN ('yovole_sso_enabled', 'hide_login_apikey',
                 'user_registration_enabled', 'password_expire_days',
                 'miniprogram_enabled');

-- ---------------------------------------------------------------- 4. 新增配置

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES

('ldap_enabled', 'false',
 'LDAP/AD 目录登录总开关。关闭后登录接口拒绝、登录页隐藏该方式、同步入口隐藏', 'login', FALSE),
('ldap_server_url', '',
 '目录服务地址（主机:端口，不含协议），如 ad.example.com:636；协议由 ldap_server_protocol 决定', 'login', FALSE),
('ldap_server_protocol', 'ldaps',
 '目录连接协议：ldap（明文 389）或 ldaps（TLS 636）。与地址分开存，避免请求体里出现 ldaps:// 字面量被前置安全设备拦截', 'login', FALSE),
('ldap_base_dn', '',
 '用户与组织根 DN，检索限制在该子树内，如 OU=总部,DC=example,DC=com', 'login', FALSE),
('ldap_bind_dn', '',
 '连接账号 DN，只用于检索用户；真实验证密码时用用户自己的 DN 再 bind 一次', 'login', FALSE),
('ldap_bind_password', '',
 '连接账号密码。明文存库、仅界面掩码回显（未修改不覆盖），请限制 system_configs 的读取权限', 'login', TRUE),
('ldap_tls_verify', 'false',
 '是否校验 LDAPS 服务器证书。内网自签证书需关闭，否则握手直接失败', 'login', FALSE),
('ldap_timeout', '10',
 '目录连接与查询超时（秒），1-60。目录不可达时应在该时间内给出提示', 'login', FALSE),
('ldap_user_filter', '(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))',
 '用户检索过滤器，{login} 会被替换为输入的登录名（已做 RFC4515 转义）', 'login', FALSE),
('ldap_attr_map',
 '{"user_name":"sAMAccountName","real_name":"displayName","remark":"distinguishedName","email":"mail","extra_data":{"mobile":"telephoneNumber","title":"title","department":"department","employee_id":"employeeID"}}',
 '平台字段 ← 目录属性映射（JSON）。user_name 必填，同时决定登录名比对属性', 'login', FALSE),
('ldap_initial_status', 'enabled',
 '同步建号的初始状态: enabled=直接启用, pending=待审核', 'login', FALSE),
('ldap_default_business_roles', '[]',
 '同步建号时分配的业务角色 ID 列表（JSON 数组）。系统身份恒为普通用户', 'login', FALSE),
('ldap_sync_schedule', 'off',
 '目录用户同步周期: off=关闭, hourly=每小时, daily=每天02:00, weekly=每周一02:00', 'login', FALSE),
('ldap_sync_scope', 'both',
 '定时同步范围: both=新建+更新资料, create_only=仅新建, refresh_only=仅更新资料', 'login', FALSE),
('login_log_retention_days', '180',
 '登录日志保留天数（30-3650），每天凌晨清理过期记录', 'login', FALSE)

ON CONFLICT ("key") DO NOTHING;

-- 补充（2026-12-08 二次修订）：同步总开关独立于登录总开关
INSERT INTO system_configs ("key", "value", "description", "category", "is_secret") VALUES
('ldap_sync_enabled', 'false', 'LDAP 用户同步总开关。关闭后下方配置不可用、定时任务随即移除', 'login', false)
ON CONFLICT ("key") DO UPDATE SET "description" = EXCLUDED."description", "category" = 'login';

-- 补充（2026-12-08 三次修订）：hide_login_apikey 的描述改为中性表述（幂等）
UPDATE "system_configs"
   SET "description" = '登录页是否提供 API Key（访问凭证）登录选项卡。'
 WHERE "key" = 'hide_login_apikey';
