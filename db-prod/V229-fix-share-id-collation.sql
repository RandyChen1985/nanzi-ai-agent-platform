-- V229: 文件/会话分享的对外 ID 改为大小写敏感排序规则（MySQL）
--
-- 背景：`share_id` 是随机串（`secrets.token_urlsafe` 派生），本应大小写敏感。
-- MySQL utf8mb4 默认 collation（utf8mb4_0900_ai_ci / utf8mb4_general_ci）不区分大小写，
-- 于是 `WHERE share_id = 'AbC...'` 会命中 `abc...` 那一行：
--   1. 访客用错误大小写也能拿到别人的分享（正确性缺陷）；
--   2. 解锁限流 key（`share:unlock:fail:<share_id>:<ip>`）按**请求传进来的**字符串计数，
--      而每次换大小写都能命中同一行——攻击者只要轮换大小写就能绕过密码爆破限流（review C7）。
-- 应用层在 V229 之前也已改成「查询后强制逐字符比对」，本迁移把数据库侧的口径也对齐；
-- PostgreSQL 原生大小写敏感，无需对应迁移脚本（与 V227 同理）。

ALTER TABLE `ai_file_shares`
  MODIFY COLUMN `share_id` VARCHAR(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT '对外链接 ID';

ALTER TABLE `ai_conversation_shares`
  MODIFY COLUMN `share_id` VARCHAR(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT '对外链接 ID';
