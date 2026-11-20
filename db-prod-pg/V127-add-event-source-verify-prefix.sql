-- V123: ai_event_sources 增加 verify_prefix（HMAC 头值前缀）（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V223-add-event-source-verify-prefix.sql 同一结构、同一语义。
-- 空/NULL 表示无前缀（裸 hex）；如 sha256= 则要求头值带此前缀。

ALTER TABLE "ai_event_sources"
    ADD COLUMN IF NOT EXISTS "verify_prefix" VARCHAR(32) NULL;

COMMENT ON COLUMN "ai_event_sources"."verify_prefix"
    IS 'HMAC 头值前缀，如 sha256=；空/NULL=无前缀';
