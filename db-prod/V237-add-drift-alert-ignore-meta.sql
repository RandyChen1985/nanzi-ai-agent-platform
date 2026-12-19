-- =============================================================================
-- V237: 元数据 Schema 漂移告警新增忽略记录信息（MySQL）
--
-- 背景：忽略语义升级为「以后不再提示」——仅物理新增字段 / 类型不匹配 /
-- 备注缺失可忽略，删除类（字段缺失 / 整表缺失）必须处理不可忽略。忽略后
-- 该差异由巡检跳过（不再生成待处理告警），但需在「已忽略」列表展示
-- 谁在什么时候忽略了它，便于事后回溯与取消忽略。
--
--   * ignored_at DATETIME NULL：忽略时间（仅 status=2 时有值；取消忽略时清空）
--   * ignored_by VARCHAR(100) NULL：忽略操作人（用户名；取消忽略时清空）
--
-- 幂等：两条独立 ALTER TABLE，重复执行时 apply_sql.py 按语句粒度忽略 1060
-- （列已存在）。存量忽略记录（status=2）两列为 NULL，前端按缺省兜底展示。
-- =============================================================================

ALTER TABLE `meta_schema_drift_alerts`
  ADD COLUMN `ignored_at` DATETIME NULL
    COMMENT '忽略时间（仅 status=2 时有值）'
    AFTER `status`;

ALTER TABLE `meta_schema_drift_alerts`
  ADD COLUMN `ignored_by` VARCHAR(100) NULL
    COMMENT '忽略操作人（用户名）'
    AFTER `ignored_at`;
