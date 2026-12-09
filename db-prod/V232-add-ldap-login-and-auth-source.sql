-- V232: LDAP/AD 目录登录接入
--
-- 本次包含四件事：
--   1. ai_agent_users 增加 auth_source（账号来源），仅作来源记录与展示
--   2. 新建 ai_agent_login_logs（登录日志，所有方式/成功失败一律记录）
--   3. 既有登录相关配置归入 category='login'（参数设置新增「登录选项」分组）
--      含 API Key 开关、SSO 开关、账号注册、密码周期、微信小程序微端开关
--   4. 新增 14 项 ldap_* / login_log_* 配置（另有 1 项 ldap_sync_enabled 见文件末尾）
--
-- 注意：只加列/建表/改 category，**不刷历史数据**。
--   auth_source 存量一律 'local'，由「同步归位」后续改写（登录不再写账号数据）。

-- ---------------------------------------------------------------- 1. 账号来源

ALTER TABLE `ai_agent_users`
  ADD COLUMN `auth_source` VARCHAR(16) NOT NULL DEFAULT 'local'
  COMMENT '账号来源: local=平台本地, ldap=目录同步建号, sso=SSO同步' AFTER `role`;

ALTER TABLE `ai_agent_users`
  ADD INDEX `idx_ai_agent_users_auth_source` (`auth_source`);

-- ---------------------------------------------------------------- 2. 登录日志

CREATE TABLE IF NOT EXISTS `ai_agent_login_logs` (
  `id`          BIGINT       NOT NULL AUTO_INCREMENT,
  `user_id`     INT          NULL COMMENT '认证通过且匹配到本地账号时才有值',
  `user_name`   VARCHAR(64)  NOT NULL COMMENT '登录名（小写归一）',
  `auth_method` VARCHAR(16)  NOT NULL COMMENT 'local/sso/ldap/apikey',
  `login_type`  VARCHAR(16)  NULL COMMENT '子方式: ad/local/ldap',
  `success`     TINYINT      NOT NULL COMMENT '1成功 0失败',
  `reason`      VARCHAR(48)  NULL COMMENT '失败原因码，成功为 NULL',
  `client_ip`   VARCHAR(50)  NULL,
  `user_agent`  VARCHAR(255) NULL COMMENT '截断到 255 字节',
  `detail`      VARCHAR(500) NULL,
  `created_at`  DATETIME     NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_login_logs_created` (`created_at`),
  KEY `idx_login_logs_user` (`user_name`),
  KEY `idx_login_logs_method` (`auth_method`),
  KEY `idx_login_logs_success` (`success`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录日志';

-- ---------------------------------------------------------------- 3. 配置归组

UPDATE `system_configs` SET `category` = 'login'
 WHERE `key` IN ('yovole_sso_enabled', 'hide_login_apikey',
                 'user_registration_enabled', 'password_expire_days',
                 'miniprogram_enabled');

-- ---------------------------------------------------------------- 4. 新增配置

INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES

-- 连接
('ldap_enabled', 'false',
 'LDAP/AD 目录登录总开关。关闭后登录接口拒绝、登录页隐藏该方式、同步入口隐藏', 'login', 0),
('ldap_server_url', '',
 '目录服务地址（主机:端口，不含协议），如 ad.example.com:636；协议由 ldap_server_protocol 决定', 'login', 0),
('ldap_server_protocol', 'ldaps',
 '目录连接协议：ldap（明文 389）或 ldaps（TLS 636）。与地址分开存，避免请求体里出现 ldaps:// 字面量被前置安全设备拦截', 'login', 0),
('ldap_base_dn', '',
 '用户与组织根 DN，检索限制在该子树内，如 OU=总部,DC=example,DC=com', 'login', 0),
('ldap_bind_dn', '',
 '连接账号 DN，只用于检索用户；真实验证密码时用用户自己的 DN 再 bind 一次', 'login', 0),
('ldap_bind_password', '',
 '连接账号密码。明文存库、仅界面掩码回显（未修改不覆盖），请限制 system_configs 的读取权限', 'login', 1),
('ldap_tls_verify', 'false',
 '是否校验 LDAPS 服务器证书。内网自签证书需关闭，否则握手直接失败', 'login', 0),
('ldap_timeout', '10',
 '目录连接与查询超时（秒），1-60。目录不可达时应在该时间内给出提示', 'login', 0),

-- 用户匹配
('ldap_user_filter', '(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))',
 '用户检索过滤器，{login} 会被替换为输入的登录名（已做 RFC4515 转义）', 'login', 0),
('ldap_attr_map',
 '{"user_name":"sAMAccountName","real_name":"displayName","remark":"distinguishedName","email":"mail","extra_data":{"mobile":"telephoneNumber","title":"title","department":"department","employee_id":"employeeID"}}',
 '平台字段 ← 目录属性映射（JSON）。user_name 必填，同时决定登录名比对属性', 'login', 0),

-- 同步建号
('ldap_initial_status', 'enabled',
 '同步建号的初始状态: enabled=直接启用, pending=待审核', 'login', 0),
('ldap_default_business_roles', '[]',
 '同步建号时分配的业务角色 ID 列表（JSON 数组）。系统身份恒为普通用户', 'login', 0),
('ldap_sync_schedule', 'off',
 '目录用户同步周期: off=关闭, hourly=每小时, daily=每天02:00, weekly=每周一02:00', 'login', 0),
('ldap_sync_scope', 'both',
 '定时同步范围: both=新建+更新资料, create_only=仅新建, refresh_only=仅更新资料', 'login', 0),

-- 登录日志
('login_log_retention_days', '180',
 '登录日志保留天数（30-3650），每天凌晨清理过期记录', 'login', 0);

-- ─────────────────────────────────────────────────────────────────────────────
-- 补充（2026-12-08 二次修订）：同步总开关独立于登录总开关
--
-- ldap_enabled        = 登录页是否提供 LDAP 入口
-- ldap_sync_enabled   = 定时同步是否执行
-- 两者都开才真正跑定时任务；关任一个都会移除已注册的任务。
-- 默认全部关闭（ldap_enabled=false、ldap_sync_enabled=false、schedule=off）：
-- 新装环境不会对目录发任何请求。
-- 分两个键是因为「临时停掉同步、但保留登录」是常见运维诉求。
-- ─────────────────────────────────────────────────────────────────────────────
INSERT INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
('ldap_sync_enabled', 'false', 'LDAP 用户同步总开关。关闭后下方同步配置不可用、定时任务随即移除', 'login', 0)
ON DUPLICATE KEY UPDATE `description` = VALUES(`description`), `category` = 'login';

-- ─────────────────────────────────────────────────────────────────────────────
-- 补充（2026-12-08 三次修订）：hide_login_apikey 的描述改为中性表述
--
-- 这个键库里存的是「是否隐藏」（true=隐藏），而参数页按「显示 API Key 登录入口」呈现。
-- 原描述「是否隐藏…开启后登录页将不再展示」与界面标题并排读着是反的。
-- 键名与取值语义都不动，只把文案改成中性，避免正文里再出现「隐藏/开启后不再展示」这种反向表述。
--
-- 该 UPDATE 幂等：已执行过的环境重跑无副作用。
-- ─────────────────────────────────────────────────────────────────────────────
UPDATE `system_configs`
   SET `description` = '登录页是否提供 API Key（访问凭证）登录选项卡。'
 WHERE `key` = 'hide_login_apikey';
