-- V121: 企业事件入站三张表（来源 / 标准事件 / 路由）（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V221-create-event-ingress.sql 同一结构、同一语义。
-- 差异只在类型：JSON -> JSONB、DATETIME(6) -> TIMESTAMP(6)、TINYINT -> BOOLEAN。
--
-- 设计取舍见 V221 注释（无外键、幂等键、source_key 可空通配、dispatch_mode 默认 direct）。

CREATE TABLE IF NOT EXISTS "ai_event_sources" (
  "id" VARCHAR(36) NOT NULL,
  "source_key" VARCHAR(64) NOT NULL,
  "name" VARCHAR(128) NOT NULL,
  "description" TEXT NULL,
  "enabled" BOOLEAN NOT NULL DEFAULT TRUE,
  "verify_header" VARCHAR(64) NOT NULL DEFAULT 'x-signature',
  "secret_ref" VARCHAR(128) NULL,
  "mapping_spec" JSONB NULL,
  "mapping_draft" JSONB NULL,
  "created_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updated_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY ("id"),
  CONSTRAINT "uk_event_sources_source_key" UNIQUE ("source_key")
);

CREATE INDEX IF NOT EXISTS "idx_event_sources_enabled"
  ON "ai_event_sources" ("enabled");

COMMENT ON TABLE "ai_event_sources" IS '企业事件来源登记';
COMMENT ON COLUMN "ai_event_sources"."source_key" IS 'URL 路径段，对接方复制用';
COMMENT ON COLUMN "ai_event_sources"."name" IS '展示名';
COMMENT ON COLUMN "ai_event_sources"."description" IS '说明';
COMMENT ON COLUMN "ai_event_sources"."enabled" IS '是否启用';
COMMENT ON COLUMN "ai_event_sources"."verify_header" IS 'HMAC 验签请求头名';
COMMENT ON COLUMN "ai_event_sources"."secret_ref" IS '密钥引用（凭据中心等）；不明文存库';
COMMENT ON COLUMN "ai_event_sources"."mapping_spec" IS '已发布的确定性映射';
COMMENT ON COLUMN "ai_event_sources"."mapping_draft" IS '编辑中草稿（含 AI 未发布稿）';

CREATE TABLE IF NOT EXISTS "ai_inbound_events" (
  "id" VARCHAR(36) NOT NULL,
  "source_key" VARCHAR(64) NOT NULL,
  "external_id" VARCHAR(255) NOT NULL,
  "type" VARCHAR(128) NOT NULL,
  "subject" VARCHAR(512) NULL,
  "summary" VARCHAR(512) NULL,
  "detail" TEXT NULL,
  "link" VARCHAR(1024) NULL,
  "status" VARCHAR(32) NOT NULL DEFAULT 'received',
  "route_hits" JSONB NULL,
  "dispatch" JSONB NULL,
  "raw_hash" VARCHAR(64) NULL,
  "raw_preview" TEXT NULL,
  "created_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updated_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY ("id"),
  CONSTRAINT "uk_inbound_event_source_external"
    UNIQUE ("source_key", "external_id")
);

CREATE INDEX IF NOT EXISTS "idx_inbound_events_source_created"
  ON "ai_inbound_events" ("source_key", "created_at");
CREATE INDEX IF NOT EXISTS "idx_inbound_events_status_created"
  ON "ai_inbound_events" ("status", "created_at");
CREATE INDEX IF NOT EXISTS "idx_inbound_events_type"
  ON "ai_inbound_events" ("type");

COMMENT ON TABLE "ai_inbound_events" IS '入站标准事件（幂等键 source_key+external_id）';
COMMENT ON COLUMN "ai_inbound_events"."source_key" IS '来源 key';
COMMENT ON COLUMN "ai_inbound_events"."external_id" IS '对方业务 id（映射得到）';
COMMENT ON COLUMN "ai_inbound_events"."type" IS '标准事件类型，如 order.paid';
COMMENT ON COLUMN "ai_inbound_events"."status"
  IS 'received/duplicate/routed/queued/dispatched/failed/unmatched';
COMMENT ON COLUMN "ai_inbound_events"."route_hits" IS '命中的路由 id 列表';
COMMENT ON COLUMN "ai_inbound_events"."dispatch"
  IS '下游 agent_id/conversation_id/run_id/error';
COMMENT ON COLUMN "ai_inbound_events"."raw_hash" IS '原文指纹';
COMMENT ON COLUMN "ai_inbound_events"."raw_preview" IS '脱敏摘要';

CREATE TABLE IF NOT EXISTS "ai_event_routes" (
  "id" VARCHAR(36) NOT NULL,
  "source_key" VARCHAR(64) NULL,
  "type_pattern" VARCHAR(128) NOT NULL,
  "dispatch_mode" VARCHAR(16) NOT NULL DEFAULT 'direct',
  "target_agent_id" VARCHAR(64) NOT NULL,
  "priority" INTEGER NOT NULL DEFAULT 100,
  "enabled" BOOLEAN NOT NULL DEFAULT TRUE,
  "prompt_template" TEXT NULL,
  "created_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updated_at" TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY ("id")
);

CREATE INDEX IF NOT EXISTS "idx_event_routes_match"
  ON "ai_event_routes" ("enabled", "source_key", "priority");
CREATE INDEX IF NOT EXISTS "idx_event_routes_target"
  ON "ai_event_routes" ("target_agent_id");

COMMENT ON TABLE "ai_event_routes" IS '事件到 Agent 的路由规则';
COMMENT ON COLUMN "ai_event_routes"."source_key" IS 'NULL=通配任意来源';
COMMENT ON COLUMN "ai_event_routes"."type_pattern"
  IS '精确 type 或尾缀通配 order.*';
COMMENT ON COLUMN "ai_event_routes"."dispatch_mode"
  IS 'direct=指定智能体执行 / orchestrated=编排协作';
COMMENT ON COLUMN "ai_event_routes"."target_agent_id" IS '目标智能体 id';
COMMENT ON COLUMN "ai_event_routes"."priority" IS '数值越小越优先';
COMMENT ON COLUMN "ai_event_routes"."enabled" IS '是否启用';
COMMENT ON COLUMN "ai_event_routes"."prompt_template"
  IS '标准事件填入首轮 user 消息的模板';
