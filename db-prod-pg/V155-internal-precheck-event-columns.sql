-- V155: ai_inbound_events 增加内部预审关联列（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V255-internal-precheck-event-columns.sql 同一结构、同一语义。
-- 列均可空，旧事件留空；集成创建时写全并按 (producer_user_id, request_key) 幂等。

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "producer_user_id" BIGINT NULL;

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "executor_user_id" BIGINT NULL;

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "task_uuid" CHAR(36) NULL;

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "request_key" CHAR(64) NULL;

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "source_task_key" CHAR(64) NULL;

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "request_payload_hash" CHAR(64) NULL;

ALTER TABLE "ai_inbound_events"
    ADD COLUMN IF NOT EXISTS "review_generation" INT NULL;

-- ADD CONSTRAINT 无 IF NOT EXISTS；用同名唯一索引实现幂等，语义等价于 UNIQUE 约束。
CREATE UNIQUE INDEX IF NOT EXISTS "uk_inbound_event_producer_request"
    ON "ai_inbound_events" ("producer_user_id", "request_key");

COMMENT ON COLUMN "ai_inbound_events"."producer_user_id"
    IS '集成 Key 解析出的用户';
COMMENT ON COLUMN "ai_inbound_events"."executor_user_id"
    IS '校验后的任务主体';
COMMENT ON COLUMN "ai_inbound_events"."task_uuid"
    IS 'picc 任务 UUID';
COMMENT ON COLUMN "ai_inbound_events"."request_key"
    IS '派发幂等键，64 位小写 hex';
COMMENT ON COLUMN "ai_inbound_events"."source_task_key"
    IS '源关系键';
COMMENT ON COLUMN "ai_inbound_events"."request_payload_hash"
    IS '规范业务参数 SHA-256';
COMMENT ON COLUMN "ai_inbound_events"."review_generation"
    IS '预审轮次';