-- V143: 事件来源 IP 策略 + 结局查询访问日志（PostgreSQL）
-- 与 MySQL 侧 db-prod/V243-event-ip-policy-and-outcome-query-logs.sql 同一语义。

ALTER TABLE "ai_event_sources"
    ADD COLUMN IF NOT EXISTS "ip_policy_json" JSONB NULL;

COMMENT ON COLUMN "ai_event_sources"."ip_policy_json"
    IS '有序 IP 策略 [{pattern,action}]；空/NULL=未配置拒绝';

UPDATE "ai_event_sources"
SET "ip_policy_json" = jsonb_build_array(
    jsonb_build_object('pattern', '0.0.0.0', 'action', 'allow')
)
WHERE "ip_policy_json" IS NULL;

CREATE TABLE IF NOT EXISTS "ai_event_outcome_query_logs" (
    "id" VARCHAR(36) NOT NULL,
    "event_id" VARCHAR(36) NULL,
    "source_key" VARCHAR(64) NULL,
    "http_status" INTEGER NOT NULL,
    "deny_reason" VARCHAR(32) NULL,
    "matched_rule" VARCHAR(128) NULL,
    "event_status" VARCHAR(32) NULL,
    "client_ip" VARCHAR(64) NULL,
    "user_agent" VARCHAR(512) NULL,
    "created_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY ("id")
);

CREATE INDEX IF NOT EXISTS "idx_outcome_query_event_created"
    ON "ai_event_outcome_query_logs" ("event_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_outcome_query_source_created"
    ON "ai_event_outcome_query_logs" ("source_key", "created_at");
CREATE INDEX IF NOT EXISTS "idx_outcome_query_created"
    ON "ai_event_outcome_query_logs" ("created_at");