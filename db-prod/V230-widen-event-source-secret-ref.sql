-- ADR §10：secret_ref 改为 enc:v1: 密文后超过 VARCHAR(128)，加宽至 512。
ALTER TABLE `ai_event_sources`
  MODIFY COLUMN `secret_ref` VARCHAR(512) NULL
  COMMENT '密钥引用：enc:v1:<ciphertext> 或 legacy plaintext:；不明文进映射/路由 JSON';
