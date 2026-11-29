-- V224: 在线分享（会话分享与文件分享）新增防截屏水印开关列（MySQL）
--
-- 背景：公开分享页支持「查看时间 + 分享人账号名」防截屏水印，需允许分享人在创建
-- 分享时按需开关（默认开启）。水印策略与 access_mode / expires_at 同级，必须持久化
-- 在分享主表（不可放易失 Redis，避免重启/淘汰后永久链接状态丢失）。
--
-- 存量数据默认值 1（开启），无需回填。
-- 幂等：两张表拆成两条独立 ALTER TABLE，重复执行时 apply_sql.py 按语句粒度忽略 1060。

ALTER TABLE `ai_conversation_shares`
  ADD COLUMN `watermark_enabled` TINYINT(1) NOT NULL DEFAULT 1
    COMMENT '公开分享页是否展示防截屏水印：1=开启，0=关闭';

ALTER TABLE `ai_file_shares`
  ADD COLUMN `watermark_enabled` TINYINT(1) NOT NULL DEFAULT 1
    COMMENT '公开分享页是否展示防截屏水印：1=开启，0=关闭';
