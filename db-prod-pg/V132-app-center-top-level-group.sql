-- =====================================================================
-- 应用中心升为一级分组（PostgreSQL）
-- 变更原因：专业模式侧栏将「应用中心」做成一级；目录页与「应用管理」一并挂入。
-- 创建时间：2026-11-20
-- 注意事项：菜单标记块由 scripts/gen_menu_seed_sql.py 从 menu_seed.py 生成，勿手改。
--           标记块之后的 UPDATE 为幂等挂靠，可重复执行。
--           本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- =====================================================================

-- >>> gen_menu_seed_sql:app-center-top-level START（本段由脚本生成，勿手改）>>>
-- ========== 菜单与权限节点 seed（1 条）==========
-- 顺序即同级排序；分组先于其子项，页面先于其功能点，因此逐条插入不需要额外的拓扑排序。

INSERT INTO "ai_agent_menus"
    ("parent_id", "node_type", "code", "permission_code", "label", "icon", "path", "active_route_names", "url", "open_mode", "sort_order", "enabled", "desktop_only", "is_landing", "builtin", "description", "created_at", "updated_at")
SELECT NULL, 'group', 'group:app_center', NULL, '应用中心', NULL, NULL, NULL, NULL, NULL, 30, TRUE, FALSE, FALSE, TRUE, NULL, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM "ai_agent_menus" m WHERE m.code = 'group:app_center');


-- ========== 给新节点腾位置：顺推同级排序（已被手工调整过则跳过）==========
UPDATE "ai_agent_menus" SET "sort_order" = 40, "updated_at" = NOW() WHERE "code" = 'group:agent_platform' AND "sort_order" = 30;
UPDATE "ai_agent_menus" SET "sort_order" = 50, "updated_at" = NOW() WHERE "code" = 'group:chatbi' AND "sort_order" = 40;
UPDATE "ai_agent_menus" SET "sort_order" = 60, "updated_at" = NOW() WHERE "code" = 'group:knowledge' AND "sort_order" = 50;
UPDATE "ai_agent_menus" SET "sort_order" = 70, "updated_at" = NOW() WHERE "code" = 'group:logs_token' AND "sort_order" = 60;
UPDATE "ai_agent_menus" SET "sort_order" = 80, "updated_at" = NOW() WHERE "code" = 'group:system' AND "sort_order" = 70;
-- <<< gen_menu_seed_sql:app-center-top-level END <<<

-- ========== 已存在的目录/管理页挂到一级分组（幂等）==========
UPDATE "ai_agent_menus"
SET "parent_id" = (SELECT g.id FROM "ai_agent_menus" g WHERE g.code = 'group:app_center'),
    "updated_at" = NOW()
WHERE "code" IN ('menu:app_center', 'menu:app_center_admin')
  AND (
      "parent_id" IS DISTINCT FROM (SELECT g.id FROM "ai_agent_menus" g WHERE g.code = 'group:app_center')
  );

-- 组内排序对齐 seed：应用中心=10、应用管理=20（仅在仍为旧值时改，避免覆盖手工排序）
UPDATE "ai_agent_menus" SET "sort_order" = 10, "updated_at" = NOW()
WHERE "code" = 'menu:app_center' AND "sort_order" <> 10;
UPDATE "ai_agent_menus" SET "sort_order" = 20, "updated_at" = NOW()
WHERE "code" = 'menu:app_center_admin' AND "sort_order" <> 20;
