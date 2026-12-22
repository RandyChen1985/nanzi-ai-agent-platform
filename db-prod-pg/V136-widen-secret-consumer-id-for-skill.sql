-- =============================================================================
-- V136: 扩展凭据绑定与使用流水的 consumer_id 列宽以支持 Skill 消费方（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V238-widen-secret-consumer-id-for-skill.sql 一一对应：
--   将 sys_secret_bindings.consumer_id 与 sys_secret_usage_logs.consumer_id
--   由 VARCHAR(36) 扩展为 VARCHAR(160)，以直接存储 `global:<skill_id>` /
--   `personal:<skill_id>`（skill_id 上限 128 字符）。
--
-- 幂等：ALTER COLUMN TYPE VARCHAR(160) 重复执行安全。
-- =============================================================================

ALTER TABLE "sys_secret_bindings"
    ALTER COLUMN "consumer_id" TYPE VARCHAR(160);

COMMENT ON COLUMN "sys_secret_bindings"."consumer_id"
    IS '消费者标识（工具 UUID 或 skill 的 global:<id> / personal:<id>）';

ALTER TABLE "sys_secret_usage_logs"
    ALTER COLUMN "consumer_id" TYPE VARCHAR(160);

COMMENT ON COLUMN "sys_secret_usage_logs"."consumer_id"
    IS '消费者标识（工具 UUID 或 skill 的 global:<id> / personal:<id>）';
