-- ADR §10：secret_ref 改为 enc:v1: 密文后超过 VARCHAR(128)，加宽至 512。
ALTER TABLE ai_event_sources
  ALTER COLUMN secret_ref TYPE VARCHAR(512);
