-- =============================================================================
-- V131: 同步日志表（LDAP 目录同步与第三方用户同步共用）
--
-- 与 MySQL V233 一一对应：表名、列名、索引名必须逐项一致。
-- 背景与设计说明见 db-prod/V233-add-sync-logs.sql 头部注释。
-- =============================================================================

CREATE TABLE IF NOT EXISTS ai_agent_sync_logs (
  id            BIGSERIAL    PRIMARY KEY,
  source        VARCHAR(32)  NOT NULL,
  trigger_type  VARCHAR(16)  NOT NULL,
  mode          VARCHAR(32)  NOT NULL,
  created       INTEGER      NOT NULL DEFAULT 0,
  updated       INTEGER      NOT NULL DEFAULT 0,
  skipped_count INTEGER      NOT NULL DEFAULT 0,
  failed_count  INTEGER      NOT NULL DEFAULT 0,
  duration_ms   INTEGER      NOT NULL DEFAULT 0,
  operator      VARCHAR(64)  NOT NULL DEFAULT '',
  error_summary VARCHAR(500) NOT NULL DEFAULT '',
  detail_json   TEXT         NULL,
  created_at    TIMESTAMP    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sync_logs_source_created ON ai_agent_sync_logs (source, created_at);
CREATE INDEX IF NOT EXISTS idx_sync_logs_created ON ai_agent_sync_logs (created_at);
CREATE INDEX IF NOT EXISTS idx_sync_logs_trigger ON ai_agent_sync_logs (trigger_type);

COMMENT ON TABLE  ai_agent_sync_logs IS '用户同步日志（LDAP / 第三方共用）';
COMMENT ON COLUMN ai_agent_sync_logs.source        IS '来源: ldap / third_party';
COMMENT ON COLUMN ai_agent_sync_logs.trigger_type  IS '触发方式: schedule / manual';
COMMENT ON COLUMN ai_agent_sync_logs.mode          IS '模式: create / refresh / both';
COMMENT ON COLUMN ai_agent_sync_logs.created       IS '新建账号数';
COMMENT ON COLUMN ai_agent_sync_logs.updated       IS '更新账号数';
COMMENT ON COLUMN ai_agent_sync_logs.skipped_count IS '跳过人数';
COMMENT ON COLUMN ai_agent_sync_logs.failed_count  IS '失败人数';
COMMENT ON COLUMN ai_agent_sync_logs.duration_ms   IS '耗时(毫秒)';
COMMENT ON COLUMN ai_agent_sync_logs.operator      IS '操作人；定时任务记节点名或 system';
COMMENT ON COLUMN ai_agent_sync_logs.error_summary IS '整体失败时的摘要（如目录不可达）';
COMMENT ON COLUMN ai_agent_sync_logs.detail_json   IS '失败明细与跳过原因分组，点开时才读';
