-- =============================================================================
-- V248: 个人工作台布局增加固定默认打开视图（MySQL）
--
-- 背景：用户可在「视图管理」里把某个视图设为默认打开。它和 active_view_id 不同：
--   active_view_id 记录当前正在看的视图；default_view_id 记录每次进入工作台时
--   优先打开的视图。切换视图不应改变用户固定的默认入口。
--
-- 不强制回填：NULL 表示用户还没固定，入口沿用 active_view_id（保持升级前行为）。
-- =============================================================================

ALTER TABLE `portal_workbench_layouts`
  ADD COLUMN `default_view_id` VARCHAR(64) NULL
    COMMENT '固定默认打开的工作台视图 ID；NULL=未固定，沿用 active_view_id'
    AFTER `active_view_id`;
