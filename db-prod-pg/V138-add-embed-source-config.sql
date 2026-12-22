-- V138: 新增全局 Embedding 配置来源键 embed_source（agent 分组）
--
-- 与 MySQL V240 迁移链保持一致。
-- 取值：''（未显式指定，兼容老环境自动回退）| 'registry'（引用模型管理）| 'manual'（独立手填）。

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
    ('embed_source', '', '全局 Embedding 配置来源：registry=从模型管理选择，manual=手动填写独立服务，留空按存量兼容规则解析', 'agent', FALSE)
ON CONFLICT ("key") DO NOTHING;
