# 技能目录常驻实施计划

> **For agentic workers:** 按任务顺序执行；每个行为先写失败测试再实现。原型：`prototypes/2026-12-23-skill-catalog-resident.html`。

**Goal:** 每轮 system prompt 都带一个带预算的可用技能目录，模型按语义选技能后再 `read_skill_instruction` 读全文；移除词法自动扫描。

**Architecture:** 新增 `app/services/ai/skills/catalog.py` 负责「可用集合 → 预算裁剪 → 目录文本」。`assemble_step` 每轮算好目录文本塞进 `PromptAssemblyInput.skill_catalog_block`，`prompt_assembler` 的 `skills` 动态段始终渲染它；`SkillInjector` 删除 `skill_auto_scan_enabled` 对应的扫描分支，挂载 / 口头点名 / 追问延续保留。

**Tech Stack:** Python 3.11、pytest、现有 `ConfigService` / `list_skill_metas` / `deduplicate_sibling_skills`。

---

### Task 1: 目录构造与预算渲染

**Files:**
- Create: `app/services/ai/skills/catalog.py`
- Test: `tests/services/ai/test_skill_catalog.py`

- [x] 先写失败测试：`build_skill_catalog_entries` 复用 `list_skill_metas` 的 `skills_custom` 白名单、`forbidden_skills`、`enabled` 过滤；个人同名优先、同源 lineage 折叠；排序 `personal` 优先 + name/id 稳定。
- [x] 先写失败测试：`render_skill_catalog` 两遍预算——Pass A 只放 `name + skill_id`；Pass B 回填截断后的 description（超 `descChars` 加 `…`）；超预算截条目并保留 `hidden` 计数；标题说明「未列出≠不存在，用 list_available_skills(keyword=...)」。
- [x] 先写失败测试：`resolve_skill_catalog_policy` 读 `skill_catalog_max_chars`（4000）、`skill_catalog_desc_chars`（100）、`skill_catalog_max_entries`（50），非法值回退/钳制。
- [x] 跑测试确认因 `catalog` 模块不存在而失败。
- [x] 最小实现 catalog 模块。目录条目仅 `skill_id/id、name、scope、description`。复用 `skill_filter_kwargs_from_config`、`list_skill_metas`、`is_skill_enabled`、`load_user_published_skill_lineage_safe`、`deduplicate_sibling_skills`，不要另写权限口径。
- [x] 跑 `tests/services/ai/test_skill_catalog.py` 通过。

### Task 2: 每轮注入目录，替换 hint

**Files:**
- Modify: `app/services/ai/prompt_assembler.py`
- Modify: `app/services/ai/pipeline/steps/assemble_step.py`
- Modify: `app/services/ai/agent_prompts.py`
- Test: `tests/ai/test_prompt_assembler.py`、`tests/services/ai/test_agent_service_skill_hint.py`

- [x] 先写失败测试：`skill_catalog_block` 有值时，无 `skills_injection` / 有 `skills_injection` 两种情况 `skills` 段都包含目录；有注入时目录不消失（可以同时存在 `[Active Skills Loaded]`）；没有目录时回退现有 `skill_discovery_hint`。
- [x] `PromptAssemblyInput` 加 `skill_catalog_block: str = ""`；`_skills_or_discovery_block` 支持它（目录与 Active Skills 用空行拼）。
- [x] `assemble_step` 用现有 `user_info`、`agent_config` 调 `build_skill_catalog_block_if_configured(...)`（同时拿目录策略），失败捕获返回空串回退 hint。
- [x] 更新 `_PLATFORM_SKILLS_USAGE_SECTION` 的文案：先看目录 → 选中后 read 全文 → 预算截断时用 list_available_skills(keyword) 搜。
- [x] 跑 `tests/ai/test_prompt_assembler.py` 与技能提示相关测试通过。

### Task 3: 删除词法自动扫描

**Files:**
- Modify: `app/services/ai/skills/injector.py`
- Test: `tests/services/ai/test_skill_trigger_hardening.py`、`tests/services/ai/test_agent_service_skill_hint.py`

- [x] 删除 `inject_skills` 里整段自动扫描（读 `skill_auto_scan_enabled/min_score/max_results`、调用 `scan_relevant_skills`、scan 注入/日志）。挂载、口头点名 `resolve_skills_from_query`、追问延续保留。
- [x] 更新/删除依赖「自动扫描注入」的旧断言：改成断言不再注入扫描结果，并同步移除 `skill_resolver` 中已废弃的词法自动扫描函数及其旧单测。
- [x] 清理测试里的旧 config mock 键与文档旧默认值说明。

### Task 4: 验证与交付

- [x] `git diff --check`
- [x] 定向跑：`tests/services/ai/test_skill_catalog.py`、`tests/ai/test_prompt_assembler.py`、`tests/services/ai/test_skill_trigger_hardening.py`、`tests/services/ai/test_agent_service_skill_hint.py`、`tests/services/ai/test_skill_scope_dedup.py`、`tests/ai/test_skill_resolver.py`、`tests/services/ai/test_skill_full_load_policy_limits.py`
- [x] `tests/CHECKLIST.md` 增加实施记录；更新 `docs`/`FAQ` 中旧自动扫描说明。
- [x] 汇报改了哪些文件、验证结果、没跑哪些。
