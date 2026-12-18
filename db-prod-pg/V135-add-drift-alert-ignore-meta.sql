-- =============================================================================
-- V135: 元数据 Schema 漂移告警新增忽略记录信息（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V237-add-drift-alert-ignore-meta.sql 一一对应：
-- 列名、类型语义逐项一致。背景与设计说明见该文件头部注释。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + 可重复设置的 COMMENT ON COLUMN。
-- 存量忽略记录（status=2）两列为 NULL，前端按缺省兜底展示。
-- =============================================================================

ALTER TABLE "meta_schema_drift_alerts"
    ADD COLUMN IF NOT EXISTS "ignored_at" TIMESTAMP NULL;

COMMENT ON COLUMN "meta_schema_drift_alerts"."ignored_at"
    IS '忽略时间（仅 status=2 时有值）';

ALTER TABLE "meta_schema_drift_alerts"
    ADD COLUMN IF NOT EXISTS "ignored_by" VARCHAR(100) NULL;

COMMENT ON COLUMN "meta_schema_drift_alerts"."ignored_by"
    IS '忽略操作人（用户名）';
