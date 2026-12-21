-- =============================================================================
-- V238: 扩展凭据绑定与使用流水的 consumer_id 列宽以支持 Skill 消费方（MySQL）
--
-- 背景：
--   支持「Skill 环境变量可视化绑定 + Bash 作用域自动注入」，复用
--   sys_secret_bindings（consumer_type='skill', slot='env:<VAR>'）与
--   sys_secret_usage_logs。
--   此前 MCP / API 工具 / 脚本工具均使用 36 位 UUID，因此 consumer_id 为
--   VARCHAR(36)；而 Skill ID 为目录名（上限 128 字符），拼接 scope 前缀
--   `global:<skill_id>` / `personal:<skill_id>` 最长可达 137 字符。
--   扩展至 VARCHAR(160) 后，uk_binding_slot（utf8mb4）总索引键长约 1568 字节，
--   远低于 InnoDB 3072 字节上限。
--
-- 幂等：MODIFY COLUMN 重复执行安全。
-- =============================================================================

ALTER TABLE `sys_secret_bindings`
  MODIFY COLUMN `consumer_id` VARCHAR(160) NOT NULL
    COMMENT '消费者标识（工具 UUID 或 skill 的 global:<id> / personal:<id>）';

ALTER TABLE `sys_secret_usage_logs`
  MODIFY COLUMN `consumer_id` VARCHAR(160) NULL
    COMMENT '消费者标识（工具 UUID 或 skill 的 global:<id> / personal:<id>）';
