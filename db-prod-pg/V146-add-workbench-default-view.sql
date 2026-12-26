-- =============================================================================
-- V146: 个人工作台布局增加固定默认打开视图（PostgreSQL）
--
-- 与 MySQL db-prod/V248-add-workbench-default-view.sql 一一对应。
-- 背景与语义见该文件头部注释：NULL 表示未固定，入口沿用 active_view_id。
-- =============================================================================

ALTER TABLE "portal_workbench_layouts"
  ADD COLUMN IF NOT EXISTS "default_view_id" VARCHAR(64);

COMMENT ON COLUMN "portal_workbench_layouts"."default_view_id"
  IS '固定默认打开的工作台视图 ID；NULL=未固定，沿用 active_view_id';
