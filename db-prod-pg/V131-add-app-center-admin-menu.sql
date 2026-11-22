-- =====================================================================
-- 应用管理菜单与可开/管理权限点（PostgreSQL）
-- 变更原因：方案 A 管理台最小闭环——列表 / 运行停用 / 权限码。
-- 创建时间：2026-11-20
-- 注意事项：菜单标记块由 scripts/gen_menu_seed_sql.py 从 menu_seed.py 生成，勿手改。
--           本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- =====================================================================

-- >>> gen_menu_seed_sql:app-center-admin START（本段由脚本生成，勿手改）>>>
-- ========== 菜单与权限节点 seed（3 条）==========
-- 顺序即同级排序；分组先于其子项，页面先于其功能点，因此逐条插入不需要额外的拓扑排序。

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:app_center'), 'element', 'element:app_center:open', NULL, '打开/调用应用（通道②）', NULL, NULL, NULL, NULL, NULL, 10, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:app_center:open');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'group:app_center'), 'page', 'menu:app_center_admin', 'menu:app_center_admin', '应用管理', 'widget', '/dashboard/app-center-admin', 'AppCenterAdmin,AppCenterAdminDetail', NULL, NULL, 20, TRUE, TRUE, FALSE, TRUE, '应用运行停用/启用与绑定查看（管理员）', NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'menu:app_center_admin');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:app_center_admin'), 'element', 'element:app_center:manage', NULL, '应用运行停用与管理', NULL, NULL, NULL, NULL, NULL, 10, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:app_center:manage');
-- <<< gen_menu_seed_sql:app-center-admin END <<<
