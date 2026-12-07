-- =====================================================================
-- 插件管理：配置表 + 调用流水 + 菜单节点（MySQL）
-- 需求：docs/superpowers/specs/2026-12-07-plugin-management-design.md
-- 创建时间：2026-12-07
-- 注意事项：菜单标记块由 scripts/gen_menu_seed_sql.py 维护；表 DDL 在标记外。
-- =====================================================================

SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS ai_plugin_settings (
  plugin_key VARCHAR(64) NOT NULL COMMENT '插件键，如 ecology10',
  enabled TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否启用',
  base_url VARCHAR(512) NULL COMMENT 'OpenAPI 基址',
  app_key VARCHAR(256) NULL COMMENT '应用标识',
  corpid VARCHAR(128) NULL COMMENT '公司 ID',
  app_secret_encrypted TEXT NULL COMMENT 'Fernet 密文',
  last_probe_at DATETIME NULL COMMENT '最近探测时间',
  last_probe_ok TINYINT(1) NULL COMMENT '最近探测是否成功',
  last_probe_message VARCHAR(512) NULL COMMENT '最近探测说明',
  updated_by VARCHAR(128) NULL COMMENT '最近配置操作人',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (plugin_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='内置插件运行配置（全局一套）';

CREATE TABLE IF NOT EXISTS ai_plugin_call_logs (
  id BIGINT NOT NULL AUTO_INCREMENT,
  plugin_key VARCHAR(64) NOT NULL COMMENT '插件键',
  sys_module VARCHAR(64) NOT NULL COMMENT '细粒度功能模块',
  request_body MEDIUMTEXT NULL COMMENT '请求报文（认证密钥位已打码）',
  response_body MEDIUMTEXT NULL COMMENT '返回报文（token 位已打码）',
  operator_name VARCHAR(128) NOT NULL DEFAULT '系统' COMMENT '操作人',
  status VARCHAR(16) NOT NULL COMMENT 'success|error',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '操作时间',
  PRIMARY KEY (id),
  KEY ix_plugin_calls_key_created (plugin_key, created_at),
  KEY ix_plugin_calls_key_status_created (plugin_key, status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='插件业务调用流水';

-- >>> gen_menu_seed_sql:plugin-management START（本段由脚本生成，勿手改）>>>
-- ========== 菜单与权限节点 seed（3 条）==========
-- 顺序即同级排序；分组先于其子项，页面先于其功能点，因此逐条插入不需要额外的拓扑排序。

INSERT INTO ai_agent_menus
    (parent_id, node_type, code, permission_code, label, icon, path, active_route_names, url, open_mode, sort_order, enabled, desktop_only, is_landing, builtin, description, created_at, updated_at)
SELECT (SELECT p.id FROM ai_agent_menus p WHERE p.code = 'group:agent_platform'), 'page', 'menu:plugin_management', 'menu:plugin_management', '插件管理', 'plugin', '/dashboard/plugins', 'PluginManagement,PluginManagementDetail', NULL, NULL, 110, 1, 0, 0, 1, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM ai_agent_menus m WHERE m.code = 'menu:plugin_management');

INSERT INTO ai_agent_menus
    (parent_id, node_type, code, permission_code, label, icon, path, active_route_names, url, open_mode, sort_order, enabled, desktop_only, is_landing, builtin, description, created_at, updated_at)
SELECT (SELECT p.id FROM ai_agent_menus p WHERE p.code = 'menu:plugin_management'), 'element', 'element:plugin_management:view', NULL, '查看插件配置与调用日志', NULL, NULL, NULL, NULL, NULL, 10, 1, 0, 0, 1, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM ai_agent_menus m WHERE m.code = 'element:plugin_management:view');

INSERT INTO ai_agent_menus
    (parent_id, node_type, code, permission_code, label, icon, path, active_route_names, url, open_mode, sort_order, enabled, desktop_only, is_landing, builtin, description, created_at, updated_at)
SELECT (SELECT p.id FROM ai_agent_menus p WHERE p.code = 'menu:plugin_management'), 'element', 'element:plugin_management:edit', NULL, '编辑配置、启停与测试连接', NULL, NULL, NULL, NULL, NULL, 20, 1, 0, 0, 1, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM ai_agent_menus m WHERE m.code = 'element:plugin_management:edit');
-- <<< gen_menu_seed_sql:plugin-management END <<<
