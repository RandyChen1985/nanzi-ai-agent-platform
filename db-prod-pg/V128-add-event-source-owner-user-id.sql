-- V124: ai_event_sources 增加 owner_user_id（派发智能体时的执行身份）（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V224-add-event-source-owner-user-id.sql 同一结构、同一语义。
-- Worker 拉起 Agent 时优先用此用户（对齐定时任务按 owner 执行）；未设置时回退
-- 环境变量 EVENT_DISPATCH_USER_ID。

ALTER TABLE "ai_event_sources"
    ADD COLUMN IF NOT EXISTS "owner_user_id" BIGINT NULL;

CREATE INDEX IF NOT EXISTS "idx_event_sources_owner_user"
    ON "ai_event_sources" ("owner_user_id");

COMMENT ON COLUMN "ai_event_sources"."owner_user_id"
    IS '事件来源所有者；异步派发 Agent 时作为会话用户身份（对齐定时任务 owner）';
