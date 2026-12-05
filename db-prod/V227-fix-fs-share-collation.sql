-- V227: 团队空间 slug 与目录授权 rel_path 改为大小写敏感排序规则（MySQL）
--
-- 背景：PostgreSQL 与 Linux 文件系统默认大小写敏感，而 MySQL utf8mb4 默认
-- collation（utf8mb4_0900_ai_ci / utf8mb4_general_ci）为大小写不敏感。
-- 这会导致 MySQL 环境下：
--   1. 同一空间内 `Docs/` 与 `docs/` 的授权互相冲突，清空 `docs` 授权会误删 `Docs` 授权；
--   2. 重命名/移动目录迁移授权时，`WHERE rel_path = 'docs' OR rel_path LIKE 'docs/%'`
--      会误改无关目录 `Docs/...` 的授权。
-- PostgreSQL 原生大小写敏感，无需对应迁移脚本。

ALTER TABLE `ai_fs_share_spaces`
  MODIFY COLUMN `slug` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT '磁盘目录名，创建时冻结，不随改名变化';

ALTER TABLE `ai_fs_share_grants`
  MODIFY COLUMN `rel_path` VARCHAR(512) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '' COMMENT '相对空间根，空串=空间根';
