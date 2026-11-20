-- V221: 企业事件入站三张表（来源 / 标准事件 / 路由）（MySQL）
--
-- 背景：企业事件驱动 P0——管理员在界面登记来源、配置映射与路由后，外部 webhook
-- 验签入库并异步派发到目标 Agent。不复用 MCP inbound 审计表；密钥只存引用
-- （secret_ref），明文不进路由/映射 JSON。
--
-- 设计取舍：
--   • 不建外键：来源停用/删除后历史事件与路由仍可读；跨环境导出导入不被父表顺序绑死。
--   • ai_inbound_events 用 UNIQUE(source_key, external_id) 做幂等去重键。
--   • ai_event_routes.source_key 可空 = 通配任意来源；dispatch_mode 默认 direct。
--
-- 幂等：CREATE TABLE IF NOT EXISTS；重复执行由 apply_sql.py 跳过已存在对象。

CREATE TABLE IF NOT EXISTS `ai_event_sources` (
  `id` VARCHAR(36) NOT NULL,
  `source_key` VARCHAR(64) NOT NULL COMMENT 'URL 路径段，对接方复制用',
  `name` VARCHAR(128) NOT NULL COMMENT '展示名',
  `description` TEXT NULL COMMENT '说明',
  `enabled` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '1=启用 0=停用',
  `verify_header` VARCHAR(64) NOT NULL DEFAULT 'x-signature'
    COMMENT 'HMAC 验签请求头名',
  `secret_ref` VARCHAR(128) NULL
    COMMENT '密钥引用（凭据中心等）；不明文存库',
  `mapping_spec` JSON NULL COMMENT '已发布的确定性映射',
  `mapping_draft` JSON NULL COMMENT '编辑中草稿（含 AI 未发布稿）',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_event_sources_source_key` (`source_key`),
  KEY `idx_event_sources_enabled` (`enabled`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='企业事件来源登记';

CREATE TABLE IF NOT EXISTS `ai_inbound_events` (
  `id` VARCHAR(36) NOT NULL,
  `source_key` VARCHAR(64) NOT NULL COMMENT '来源 key',
  `external_id` VARCHAR(255) NOT NULL COMMENT '对方业务 id（映射得到）',
  `type` VARCHAR(128) NOT NULL COMMENT '标准事件类型，如 order.paid',
  `subject` VARCHAR(512) NULL,
  `summary` VARCHAR(512) NULL,
  `detail` TEXT NULL,
  `link` VARCHAR(1024) NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'received'
    COMMENT 'received/duplicate/routed/queued/dispatched/failed/unmatched',
  `route_hits` JSON NULL COMMENT '命中的路由 id 列表',
  `dispatch` JSON NULL COMMENT '下游 agent_id/conversation_id/run_id/error',
  `raw_hash` VARCHAR(64) NULL COMMENT '原文指纹',
  `raw_preview` TEXT NULL COMMENT '脱敏摘要',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_inbound_event_source_external` (`source_key`, `external_id`),
  KEY `idx_inbound_events_source_created` (`source_key`, `created_at`),
  KEY `idx_inbound_events_status_created` (`status`, `created_at`),
  KEY `idx_inbound_events_type` (`type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='入站标准事件（幂等键 source_key+external_id）';

CREATE TABLE IF NOT EXISTS `ai_event_routes` (
  `id` VARCHAR(36) NOT NULL,
  `source_key` VARCHAR(64) NULL COMMENT 'NULL=通配任意来源',
  `type_pattern` VARCHAR(128) NOT NULL COMMENT '精确 type 或尾缀通配 order.*',
  `dispatch_mode` VARCHAR(16) NOT NULL DEFAULT 'direct'
    COMMENT 'direct=指定智能体执行 / orchestrated=编排协作',
  `target_agent_id` VARCHAR(64) NOT NULL COMMENT '目标智能体 id',
  `priority` INT NOT NULL DEFAULT 100 COMMENT '数值越小越优先',
  `enabled` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '1=启用 0=停用',
  `prompt_template` TEXT NULL COMMENT '标准事件填入首轮 user 消息的模板',
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `idx_event_routes_match` (`enabled`, `source_key`, `priority`),
  KEY `idx_event_routes_target` (`target_agent_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='事件到 Agent 的路由规则';
