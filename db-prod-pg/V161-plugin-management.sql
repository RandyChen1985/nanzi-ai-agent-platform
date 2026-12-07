-- =====================================================================
-- 插件管理：配置表 + 调用流水 + 菜单节点（PostgreSQL）
-- 需求：docs/superpowers/specs/2026-12-07-plugin-management-design.md
-- 创建时间：2026-12-07
-- =====================================================================

CREATE TABLE IF NOT EXISTS ai_plugin_settings (
  plugin_key VARCHAR(64) PRIMARY KEY,
  enabled BOOLEAN NOT NULL DEFAULT FALSE,
  base_url VARCHAR(512) NULL,
  app_key VARCHAR(256) NULL,
  corpid VARCHAR(128) NULL,
  app_secret_encrypted TEXT NULL,
  last_probe_at TIMESTAMP NULL,
  last_probe_ok BOOLEAN NULL,
  last_probe_message VARCHAR(512) NULL,
  updated_by VARCHAR(128) NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_plugin_call_logs (
  id BIGSERIAL PRIMARY KEY,
  plugin_key VARCHAR(64) NOT NULL,
  sys_module VARCHAR(64) NOT NULL,
  request_body TEXT NULL,
  response_body TEXT NULL,
  operator_name VARCHAR(128) NOT NULL DEFAULT '系统',
  status VARCHAR(16) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_plugin_calls_key_created
  ON ai_plugin_call_logs (plugin_key, created_at);
CREATE INDEX IF NOT EXISTS ix_plugin_calls_key_status_created
  ON ai_plugin_call_logs (plugin_key, status, created_at);

-- >>> gen_menu_seed_sql:plugin-management START（本段由脚本生成，勿手改）>>>
-- ========== 菜单与权限节点 seed（3 条）==========
-- 顺序即同级排序；分组先于其子项，页面先于其功能点，因此逐条插入不需要额外的拓扑排序。

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'group:agent_platform'), 'page', 'menu:plugin_management', 'menu:plugin_management', '插件管理', 'plugin', '/dashboard/plugins', 'PluginManagement,PluginManagementDetail', NULL, NULL, 110, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'menu:plugin_management');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:plugin_management'), 'element', 'element:plugin_management:view', NULL, '查看插件配置与调用日志', NULL, NULL, NULL, NULL, NULL, 10, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:plugin_management:view');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:plugin_management'), 'element', 'element:plugin_management:edit', NULL, '编辑配置、启停与测试连接', NULL, NULL, NULL, NULL, NULL, 20, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:plugin_management:edit');
-- <<< gen_menu_seed_sql:plugin-management END <<<
