-- V124: 在线分享（会话分享与文件分享）新增防截屏水印开关列（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V224-add-share-watermark-enabled.sql 保持同一结构：
--   watermark_enabled  BOOLEAN NOT NULL DEFAULT TRUE（存量行默认开启，无需回填）
--
-- 幂等：使用 ADD COLUMN IF NOT EXISTS + 可重复设置的 COMMENT ON COLUMN。

ALTER TABLE "ai_conversation_shares"
    ADD COLUMN IF NOT EXISTS "watermark_enabled" BOOLEAN NOT NULL DEFAULT TRUE;

COMMENT ON COLUMN "ai_conversation_shares"."watermark_enabled"
    IS '公开分享页是否展示防截屏水印：TRUE=开启，FALSE=关闭';

ALTER TABLE "ai_file_shares"
    ADD COLUMN IF NOT EXISTS "watermark_enabled" BOOLEAN NOT NULL DEFAULT TRUE;

COMMENT ON COLUMN "ai_file_shares"."watermark_enabled"
    IS '公开分享页是否展示防截屏水印：TRUE=开启，FALSE=关闭';
