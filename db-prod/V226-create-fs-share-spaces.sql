-- V226: 团队共享空间与目录级授权（MySQL）
--
-- 与 PostgreSQL 侧 db-prod-pg/V126-create-fs-share-spaces.sql 同结构、同语义、同名索引。
--
-- 为什么单独两张表、不复用 ai_agent_resource_permissions：
-- 后者是「谁被禁用某资源」的开关表（resource_type + resource_id + enabled），
-- 没有路径维度、没有读写级别，表达不了「/财务/2026预算 给财务部只读」。
--
-- 为什么不建外键：与 ai_agent_departments / ai_agent_user_role_relations 保持一致。
-- 代价是删用户、删部门后授权行会变成悬挂数据；判定侧按 target_id 匹配，悬挂行永不命中
-- 任何人，安全上无影响。清理留作后续维护脚本（本期不做）。
--
-- 两处列宽是刻意的：
--   - rel_path 取 VARCHAR(512)，**不能写 1024**。唯一键
--     ux_fs_share_grants_target 必须把 rel_path 整列编进索引，utf8mb4 下：
--       512*4 = 2048（rel_path）+ 36*4 = 144（space_id）+ 16*4 = 64（target_type）+ 8（target_id）
--       = 2264 字节 < InnoDB 3072 上限 ✅
--     写 1024 时 rel_path 一列就是 4096 字节，建表直接报
--     「Specified key was too long; max key length is 3072 bytes (Error 1071)」。
--     512 字≈20 层目录，够用；超出由授权接口在写入前拒绝（见 normalize_rel_path 的长度校验）。
--   - slug 是磁盘目录名，创建时冻结：改名不能让磁盘路径漂移，因此与 name 分开存。
--
-- 不给 rel_path 单独建二级索引：同样受键长限制，且按 space_id 过滤后授权记录只有几十条，
-- 路径比对在内存里做足够。
CREATE TABLE IF NOT EXISTS `ai_fs_share_spaces` (
  `id` VARCHAR(36) NOT NULL COMMENT '空间标识',
  `slug` VARCHAR(64) NOT NULL COMMENT '磁盘目录名，创建时冻结，不随改名变化',
  `name` VARCHAR(120) NOT NULL COMMENT '展示名',
  `owner_user_id` BIGINT NOT NULL COMMENT '空间所有者',
  `description` VARCHAR(255) DEFAULT NULL,
  `status` TINYINT NOT NULL DEFAULT 1 COMMENT '0=停用 1=启用',
  `created_at` DATETIME DEFAULT NULL,
  `updated_at` DATETIME DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_fs_share_spaces_slug` (`slug`),
  KEY `idx_fs_share_spaces_owner` (`owner_user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='团队共享空间';

CREATE TABLE IF NOT EXISTS `ai_fs_share_grants` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `space_id` VARCHAR(36) NOT NULL COMMENT '归属空间',
  -- 512 而不是 1024：唯一键要把整列编进索引，utf8mb4 下 512*4=2048 字节，
  -- 加上 space_id(144)+target_type(64)+target_id(8) 共 2264 字节，安全落在 InnoDB
  -- 3072 字节上限内；写 1024 时 4096 字节会直接报 Error 1071（Key too long）。
  `rel_path` VARCHAR(512) NOT NULL DEFAULT '' COMMENT '相对空间根，空串=空间根',
  `target_type` VARCHAR(16) NOT NULL COMMENT 'user / dept / role',
  `target_id` BIGINT NOT NULL COMMENT '用户 / 部门 / 角色 id',
  `include_children` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '仅 dept：是否含下级部门',
  `permission` VARCHAR(16) NOT NULL DEFAULT 'read' COMMENT 'read / write',
  `created_by` BIGINT DEFAULT NULL,
  `created_at` DATETIME DEFAULT NULL,
  `updated_at` DATETIME DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_fs_share_grants_target` (`space_id`, `rel_path`, `target_type`, `target_id`),
  KEY `idx_fs_share_grants_space` (`space_id`),
  KEY `idx_fs_share_grants_target` (`target_type`, `target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='团队空间目录级授权';
