-- =====================================================================
-- 事件中心菜单（PostgreSQL）
-- 变更原因：企业事件管理 P0 —— 专业模式侧栏增加「事件中心」入口与功能点。
-- 需求背景：docs/superpowers/specs/2026-11-19-enterprise-event-management-design.md
-- 创建时间：2026-11-19
-- 注意事项：表结构已由 V121-create-event-ingress.sql 建立；本文件只插菜单节点。
--           菜单标记块由 scripts/gen_menu_seed_sql.py 从 menu_seed.py 生成，勿手改。
--           本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- =====================================================================

-- >>> gen_menu_seed_sql:event-center START（本段由脚本生成，勿手改）>>>
-- ========== 菜单与权限节点 seed（4 条）==========
-- 顺序即同级排序；分组先于其子项，页面先于其功能点，因此逐条插入不需要额外的拓扑排序。

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'group:agent_platform'), 'page', 'menu:event_center', 'menu:event_center', '事件中心', 'signal', '/dashboard/event-sources', 'EventSources,EventSourceDetail,InboundEvents', NULL, NULL, 120, TRUE, TRUE, FALSE, TRUE, '企业事件来源、路由与入站日志（专业/管理）', NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'menu:event_center');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:event_center'), 'element', 'element:event_source:manage', NULL, '事件来源管理（登记 / 启停 / 映射发布）', NULL, NULL, NULL, NULL, NULL, 10, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:event_source:manage');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:event_center'), 'element', 'element:event_route:manage', NULL, '事件路由管理', NULL, NULL, NULL, NULL, NULL, 20, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:event_route:manage');

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'menu:event_center'), 'element', 'element:event:read', NULL, '入站事件查看与重放', NULL, NULL, NULL, NULL, NULL, 30, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'element:event:read');
-- <<< gen_menu_seed_sql:event-center END <<<
