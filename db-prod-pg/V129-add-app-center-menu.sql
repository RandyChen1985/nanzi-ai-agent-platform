-- =====================================================================
-- 应用中心菜单（PostgreSQL）
-- 变更原因：智能助手分组增加「应用中心」原型目录入口。
-- 创建时间：2026-11-20
-- 注意事项：菜单标记块由 scripts/gen_menu_seed_sql.py 从 menu_seed.py 生成，勿手改。
--           本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
--           前端路由 /dashboard/app-center 已注册且不挂 meta.perm；未跑本迁移时
--           仍可通过用户模式「更多 → 应用中心」或直达 URL 打开（fallback）。
-- =====================================================================

-- >>> gen_menu_seed_sql:app-center START（本段由脚本生成，勿手改）>>>
-- ========== 菜单与权限节点 seed（1 条）==========
-- 顺序即同级排序；分组先于其子项，页面先于其功能点，因此逐条插入不需要额外的拓扑排序。

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT (SELECT p.id FROM "ai_agent_menus" p WHERE p.code = 'group:app_center'), 'page', 'menu:app_center', NULL, '应用中心', 'widget', '/dashboard/app-center', 'AppCenter,AppApproval,AppExpenseAnalysis,AppStub', NULL, NULL, 10, TRUE, FALSE, FALSE, TRUE, '场景应用目录；打开/调用另受 element:app_center:open 约束', NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'menu:app_center');
-- <<< gen_menu_seed_sql:app-center END <<<
