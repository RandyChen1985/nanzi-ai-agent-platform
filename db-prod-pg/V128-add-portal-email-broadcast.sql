-- V128: 群发记录表支持「邮件群发」（PostgreSQL）
--
-- 与 db-prod/V230-add-portal-email-broadcast.sql 同构，两套迁移不可混用。
-- 本迁移是一次性到位的完整形态：10 个新列 + 通道索引 + 两个节奏配置键都在这里
-- （progress_at 曾一度单独拆成 V129，因尚未发布、按首次部署整理并回本文件）。
-- 差异只在类型与幂等写法：JSON -> JSONB、DATETIME -> TIMESTAMP、
-- ADD COLUMN 用 IF NOT EXISTS（PG 支持，便于手工重跑）。
--
-- 设计取舍与取值口径见 V230 的注释。

ALTER TABLE portal_broadcast_records
  ADD COLUMN IF NOT EXISTS channel VARCHAR(16) NOT NULL DEFAULT 'portal',
  ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'sent',
  ADD COLUMN IF NOT EXISTS mailable_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS skipped_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS sent_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS failed_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS failed_samples JSONB NULL,
  ADD COLUMN IF NOT EXISTS started_at TIMESTAMP NULL,
  ADD COLUMN IF NOT EXISTS finished_at TIMESTAMP NULL,
  ADD COLUMN IF NOT EXISTS progress_at TIMESTAMP NULL;

CREATE INDEX IF NOT EXISTS idx_portal_broadcast_records_channel_created
    ON portal_broadcast_records (channel, created_at);

COMMENT ON COLUMN portal_broadcast_records.channel IS '投递通道：portal=站内信（同步批量落库）/ email=邮件（后台逐人 SMTP）';
COMMENT ON COLUMN portal_broadcast_records.status IS '发送状态：sent=已完成（站内信恒为此值）/ queued / running / done / aborted / failed';
COMMENT ON COLUMN portal_broadcast_records.mailable_count IS '邮件：实际待发封数（命中账号里填写了邮箱的部分）';
COMMENT ON COLUMN portal_broadcast_records.skipped_count IS '邮件：因未填写邮箱被跳过的人数，不计为失败';
COMMENT ON COLUMN portal_broadcast_records.sent_count IS '邮件：已成功投递封数（进度）';
COMMENT ON COLUMN portal_broadcast_records.failed_count IS '邮件：投递失败封数';
COMMENT ON COLUMN portal_broadcast_records.failed_samples IS '失败明细样本（最多 50 条：user_id / email / reason），完整失败只统计不落盘';
COMMENT ON COLUMN portal_broadcast_records.started_at IS '邮件：任务实际开始时间';
COMMENT ON COLUMN portal_broadcast_records.finished_at IS '邮件：任务结束时间（done/aborted/failed）';
COMMENT ON COLUMN portal_broadcast_records.progress_at IS '邮件：最近一次进度心跳。护栏据此判断任务是否还活着，防止僵尸记录永久锁死群发';

-- ---------------------------------------------------------------------------
-- 多进程互斥：同一时刻只允许一条「活跃」邮件群发
--
-- 与 MySQL V230 同一目的，只是 PostgreSQL 有部分索引（partial index），可以直接
-- 把条件写进索引谓词，不必像 MySQL 那样先造一个生成列。
-- 并发护栏的进程内锁在「后端单进程」下成立；一旦有第二个进程（--workers、多副本、
-- 滚动发布期间的双活），靠它就拦不住重复群发 —— 这条唯一索引是权威保护：
-- 第二条活跃记录插入必然撞唯一键，与进程数无关。
-- ---------------------------------------------------------------------------

CREATE UNIQUE INDEX IF NOT EXISTS uk_portal_broadcast_active_email
    ON portal_broadcast_records (channel)
    WHERE channel = 'email' AND status IN ('queued', 'running');

-- ---------------------------------------------------------------------------
-- 发送节奏配置（对应 MySQL V230 的同一段）：可配原因与取值口径见该迁移注释。
-- ---------------------------------------------------------------------------

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
('email_broadcast_interval_ms', '300', '邮件群发时每封信之间的间隔（毫秒）。用于匹配 SMTP 服务商的发送频率限制，0 表示不等待', 'email', FALSE),
('email_broadcast_max_retries', '2', '邮件群发单封发送失败后的重试次数（0 表示不重试）。重试仍在后台任务内完成并计入失败统计', 'email', FALSE)
ON CONFLICT ("key") DO NOTHING;
