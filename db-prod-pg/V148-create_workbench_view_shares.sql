-- =============================================================================
-- V148: 工作台视图分享（PostgreSQL）
--
-- 与 MySQL V250 一一对应：表名、列名、索引名、语义逐项一致。
-- 背景与设计说明见 db-prod/V250-create_workbench_view_shares.sql 头部注释。
-- =============================================================================

CREATE TABLE IF NOT EXISTS portal_workbench_view_shares (
  id             VARCHAR(36)  NOT NULL PRIMARY KEY,
  source_user_id BIGINT       NOT NULL,
  source_view_id VARCHAR(64)  NOT NULL,
  name           VARCHAR(32)  NOT NULL,
  snapshot_json  JSONB        NOT NULL,
  message        VARCHAR(120) NULL,
  targets_json   JSONB        NOT NULL,
  created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_wb_view_share_source
  ON portal_workbench_view_shares (source_user_id, created_at);

CREATE TABLE IF NOT EXISTS portal_workbench_view_share_recipients (
  id               VARCHAR(36) NOT NULL PRIMARY KEY,
  share_id         VARCHAR(36) NOT NULL,
  target_user_id   BIGINT      NOT NULL,
  status           VARCHAR(16) NOT NULL DEFAULT 'PENDING',
  accepted_view_id VARCHAR(64) NULL,
  created_at       TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
  responded_at     TIMESTAMP   NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_portal_workbench_view_share_recipient
  ON portal_workbench_view_share_recipients (share_id, target_user_id);

CREATE INDEX IF NOT EXISTS idx_wb_view_share_recipients_share
  ON portal_workbench_view_share_recipients (share_id, status);

CREATE INDEX IF NOT EXISTS idx_wb_view_share_recipients_target
  ON portal_workbench_view_share_recipients (target_user_id, status, created_at);

COMMENT ON TABLE  portal_workbench_view_shares IS '工作台视图分享批次';
COMMENT ON COLUMN portal_workbench_view_shares.id IS '分享批次 ID（UUID）';
COMMENT ON COLUMN portal_workbench_view_shares.source_user_id IS '分享人用户 ID（ai_agent_users.id）';
COMMENT ON COLUMN portal_workbench_view_shares.source_view_id IS '分享时来源工作台视图 ID';
COMMENT ON COLUMN portal_workbench_view_shares.name IS '分享时的视图名称快照';
COMMENT ON COLUMN portal_workbench_view_shares.snapshot_json IS '不可变视图快照（id/name/preset/widgets）';
COMMENT ON COLUMN portal_workbench_view_shares.message IS '附言，最多 120 字';
COMMENT ON COLUMN portal_workbench_view_shares.targets_json IS '原始分享目标摘要（user/department/role）';

COMMENT ON TABLE  portal_workbench_view_share_recipients IS '工作台视图分享逐接收人状态';
COMMENT ON COLUMN portal_workbench_view_share_recipients.share_id IS '所属分享批次 ID';
COMMENT ON COLUMN portal_workbench_view_share_recipients.target_user_id IS '接收人用户 ID';
COMMENT ON COLUMN portal_workbench_view_share_recipients.status IS 'PENDING 待保存、ACCEPTED 已保存';
COMMENT ON COLUMN portal_workbench_view_share_recipients.accepted_view_id IS '接收人侧保存出的工作台视图 ID';
COMMENT ON COLUMN portal_workbench_view_share_recipients.responded_at IS '接受并保存时间';
