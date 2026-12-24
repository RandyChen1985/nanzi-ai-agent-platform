# 技能目录参数配置实施计划

> **For agentic workers:** 按任务顺序执行；每个行为先写失败测试再实现。原型：`prototypes/2026-12-24-skill-catalog-settings.html`。

**Goal:** 把技能目录常驻的 3 个预算参数放进「系统配置 → 参数配置 → 上下文管理」分组，可保存并由前端错误校验、后端强制约束。

**Architecture:** `catalog.py` 继续作为默认值 / 字符钳制的唯一来源，新增配置写入校验；`config_service.validate_config_update` 在写入前拒绝非整数与越界值。数据库通过 MySQL V241 / PG V139 幂等新增 3 个 `agent_context` 配置。前端由 `CONFIG_SECTIONS.agent_context` 新增「技能目录」分区，沿用参数卡与专用数字输入；上下文管理可视化说明同步 14 项并新增技能目录页签。

**Tech Stack:** Python 3.11、pytest、FastAPI / ConfigService、Vue 3 + TypeScript、MySQL/PostgreSQL 迁移。

---

### Task 1: 后端配置校验

**Files:**
- Modify: `app/services/ai/skills/catalog.py`
- Modify: `app/services/config_service.py`
- Test: `tests/test_skill_catalog_config_validation.py`

- 先写失败测试：三个键接受各自范围内整数（含边界、trim 后数字），拒绝空串 / 小数 / 带单位 / 越界。
- 跑测试，确认失败原因是缺校验。
- 在 `catalog.py` 抽出 `SKILL_CATALOG_LIMITS` 和 `validate_skill_catalog_setting()`；`resolve_skill_catalog_policy` 复用同一组边界，保证写入校验与读取侧钳制同口径。
- `validate_config_update` 遇到三个键时调用校验；错误文案带键名与范围。
- 跑测试确认通过，再跑 `tests/services/ai/test_skill_catalog.py` 回归。

### Task 2: 数据库迁移

**Files:**
- Create: `db-prod/V241-add-skill-catalog-configs.sql`
- Create: `db-prod-pg/V139-add-skill-catalog-configs.sql`
- Test: `tests/test_skill_catalog_config_migration_contract.py`

- 先写失败测试：两份迁移存在、包含 3 行、默认值 4000 / 100 / 50、分类均为 `agent_context`、非密钥、两方言逐字段一致、说明不超过 255 字、幂等子句存在。
- 最小实现两份迁移：MySQL `INSERT IGNORE`，PG `ON CONFLICT ("key") DO NOTHING`。
- 跑迁移契约测试与 `tests/test_image_edit_configs_migration_contract.py` 的全仓说明长度扫描。

### Task 3: 前端配置入口与专用控件

**Files:**
- Modify: `frontend/src/constants/configSchema.ts`
- Modify: `frontend/src/views/SystemConfig.vue`
- Test: `tests/frontend/test_skill_catalog_config_ui_contract.py`

- 先写失败契约：`agent_context` 的第 3 个分区为「技能目录」，items 为 3 个新键；`CONFIG_ITEM_META` 有中文名 / 默认值；短说明与专用预设存在；分组副标题提到技能目录。
- 实现 `CONFIG_SECTIONS.agent_context` 新分区（历史压缩之后、工具结果配额之前），`CONFIG_ITEM_META` 补标题 / 默认值，`configShortDescriptions` / `CONFIG_TIPS` 补说明。
- `SystemConfig.vue` 给 3 个键加纯数字输入（复用 `handleDigitsOnlyKeydown/Input`）及常用档位、范围提示；不写死第二份排序。
- 跑定向前端契约与模板编译、`vue-tsc -b`。

### Task 4: 可视化说明同步

**Files:**
- Modify: `frontend/src/constants/contextManagementGuide.ts`
- Modify: `frontend/src/components/system/ContextManagementGuideModal.vue`
- Modify: `tests/frontend/test_context_management_visual_guide_contract.py`

- 把 11 项文案改为 14 项，覆盖守卫由 11 改为 14。
- `ContextGuideGroupId` / tabs / groups 增加「技能目录」；3 个参数编号 12~14，默认值、单位、说明、调大调小、误解提醒补全。
- 弹层增加「技能目录」页签：两遍预算示意 + 3 张参数卡；总览加入 12~14 胶囊并更新「14 项」文案。
- 跑图解契约与前端相关定向测试。

### Task 5: 收尾验证

- 更新 `tests/CHECKLIST.md` 的实现记录。
- 跑相关后端（配置校验 / 迁移契约 / 技能目录回归）与前端契约 / `compile_vue_templates.cjs` / `vue-tsc -b`。
- `git diff --check`；不运行 `./dev.sh`、不执行数据库 SQL、不主动 commit。
