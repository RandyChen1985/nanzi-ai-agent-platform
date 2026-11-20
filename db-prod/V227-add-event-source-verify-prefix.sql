-- V223: ai_event_sources 增加 verify_prefix（HMAC 头值前缀）（MySQL）
--
-- 背景：验签支持可选前缀（如 GitHub 的 sha256=）。空/NULL 表示无前缀，
-- 对比裸 hex digest。映射助手可建议该值，需持久化到来源而非仅回响应。
--
-- 幂等：apply_sql.py 按语句忽略 1060（列已存在）。

ALTER TABLE `ai_event_sources`
  ADD COLUMN `verify_prefix` VARCHAR(32) NULL
    COMMENT 'HMAC 头值前缀，如 sha256=；空/NULL=无前缀'
    AFTER `verify_header`;
