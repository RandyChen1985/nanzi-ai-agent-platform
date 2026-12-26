-- =============================================================================
-- V144: 个人工作台布局增加乐观锁 revision（PostgreSQL）
--
-- 与 MySQL db-prod/V246-add-workbench-layout-revision.sql 一一对应。
-- 背景、默认值与语义见该文件头部注释。
-- =============================================================================

ALTER TABLE "portal_workbench_layouts"
    ADD COLUMN IF NOT EXISTS "revision" INTEGER NOT NULL DEFAULT 1;

COMMENT ON COLUMN "portal_workbench_layouts"."revision"
    IS '布局修订号，每次成功保存 +1（乐观锁）';
