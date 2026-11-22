-- =====================================================================
-- 应用中心 catalog 变更审计（MySQL）
-- 变更原因：飞书式治理——上架/启停/绑定须长期可查。
-- 依据：docs/release/app-center-publish-security.md
-- 创建时间：2026-11-20
-- =====================================================================

SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS ai_app_catalog_audit_logs (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    app_id VARCHAR(64) NOT NULL COMMENT '稳定 app_id',
    action VARCHAR(64) NOT NULL COMMENT 'listing|runtime|binding',
    user_id BIGINT NULL COMMENT '操作人 ID',
    user_name VARCHAR(64) NULL COMMENT '操作人账号快照',
    status_code INT NOT NULL DEFAULT 200 COMMENT 'HTTP 状态',
    detail JSON NULL COMMENT '变更前后等细节',
    client_ip VARCHAR(50) NULL,
    error_message TEXT NULL,
    created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_acal_app_created (app_id, created_at),
    KEY idx_acal_action_created (action, created_at),
    KEY idx_acal_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='应用中心目录/运行/绑定变更审计';
