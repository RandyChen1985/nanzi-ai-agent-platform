-- V139: 新增技能目录常驻的三个预算参数（agent_context 分组）
--
-- 与 MySQL V241 迁移链保持一致。
-- 背景：每轮 system prompt 的技能目录已有默认预算 4000 字符 / 100 字描述 /
-- 50 条上限，但一直只能改代码。现在把三项落到系统配置页的「上下文管理」
-- 分组：上下文预算 → 历史压缩 → 技能目录 → 工具结果配额。
-- 默认值与 catalog.py 的 DEFAULT 常量一致；已有值不覆盖。

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
    ('skill_catalog_max_chars', '4000', '本轮技能目录总字符预算（默认 4000，范围 800-20000），含标题、条目与末尾提示；预算不足时先丢描述再少列条目', 'agent_context', FALSE),
    ('skill_catalog_desc_chars', '100', '技能目录中单条 description 的最大字符数（默认 100，范围 20-500），超出会截断并追加省略号；不影响名称与 skill_id', 'agent_context', FALSE),
    ('skill_catalog_max_entries', '50', '本轮技能目录最多列出的技能条数（默认 50，范围 1-200）；超出部分会提示用 list_available_skills 搜索', 'agent_context', FALSE)
ON CONFLICT ("key") DO NOTHING;
