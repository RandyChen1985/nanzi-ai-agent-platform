# 智能体头像图标库扩充实现计划

**Goal:** 将智能体头像预设从 18 个扩充到 100 个，并把头像字段改成「常用 12 个 + 更多」快选行和可搜索、可分组的图标选择弹框。

**Architecture:** 100 条图标元数据放在纯函数模块 `agentAvatarLibrary.ts`（不依赖 SVG import，Node 可直接跑行为测试）；`presetAgentAvatars.ts` 负责把默认头像绑定到打包资源、其余项拼成 `/agent-avatars/*.svg` 短路径。`AgentAvatarPickerModal.vue` 只负责选择弹框，`AgentAvatarField.vue` 负责字段内的快选行和宽度自适应。图标资源沿用 `frontend/public/agent-avatars/`，不引入 data URI。

**Tech Stack:** Vue 3 + TypeScript + Tailwind CSS 3，契约测试用 pytest，纯函数行为测试用 Node（`--experimental-strip-types`）。

**边界：** 只改 `AgentAvatarField`（新建 / 编辑智能体共用）；全局 AI 头像设置沿用同一份预设数据，本次不改它的展示结构。不新增表结构、不改后端。

---

### Task 1：图标库纯函数与 100 条元数据

**Files:**
- Create: `frontend/src/utils/agentAvatarLibrary.ts`
- Modify: `frontend/src/utils/presetAgentAvatars.ts`
- Create: `tests/frontend/agent_avatar_library.mjs`
- Create: `tests/frontend/test_agent_avatar_library_contract.py`

- [x] **Step 1：写失败测试。** 行为测试覆盖：100 条记录、分组计数 14/20/16/18/18/14、12 个常用 id 都存在且唯一、按名称/分组/id 搜索、分组与搜索叠加、分组标签计数、空值选默认、按 URL 反查预设、非默认预设拼成短路径、快选数量按容器宽度计算。
- [x] **Step 2：跑测试确认失败。** 运行 `node --experimental-strip-types --no-warnings tests/frontend/agent_avatar_library.mjs`，预期因模块不存在而失败。
- [x] **Step 3：实现。** 导出 `AGENT_AVATAR_GROUPS`、`PRESET_AGENT_AVATAR_RECORDS`、`QUICK_AGENT_AVATAR_IDS`、`agentAvatarUrl`、`filterAgentAvatars`、`buildAgentAvatarGroupTabs`、`findAgentAvatarPresetIdByValue`、`isAgentAvatarPresetSelected`、`getVisibleAgentAvatarCount`。`presetAgentAvatars.ts` 由记录生成 `PRESET_AGENT_AVATARS`，保留原有导出与长度校验。
- [x] **Step 4：跑测试确认通过。**

### Task 2：补齐 82 张 SVG 资源

**Files:**
- Create: `frontend/public/agent-avatars/nanzi-agent-avatar-<id>.svg`（82 张，来自已确认原型）
- Modify: `tests/frontend/test_embed_chat_agent_avatar_contract.py`

- [x] **Step 1：契约测试先改。** 旧断言（18 款、17 个字面量 URL）改为按记录遍历：共 100 条、99 张静态资源、每张可解析为 SVG 且小于 4KB、旧 17 款仍存在、无 data URI。
- [x] **Step 2：确认红。** 运行 `pytest --confcutdir=tests/frontend tests/frontend/test_agent_avatar_library_contract.py tests/frontend/test_embed_chat_agent_avatar_contract.py -q`。
- [x] **Step 3：从原型生成资源。** 用脚本读取 `prototypes/2026-12-31-agent-avatar-icon-library.html` 的图标定义，只为新增 id 写 SVG（不覆盖现有 17 张）。
- [x] **Step 4：确认绿。**

### Task 3：图标选择弹框组件

**Files:**
- Create: `frontend/src/components/agent/AgentAvatarPickerModal.vue`

- [x] **Step 1：写契约测试。** 断言 Teleport 到 body、`role="dialog"` / `aria-modal`、Esc 关闭且阻止冒泡、点遮罩关闭、分组标签、搜索框、网格、草稿选中、确认才 emit、取消不改值、默认项确认后 emit 空串、焦点陷阱与焦点归还、滚动锁定、复用纯函数过滤。
- [x] **Step 2：确认红。**
- [x] **Step 3：实现弹框。** 打开时重置分组/搜索并聚焦当前选中项；搜索与分组叠加；空态可切到全部；底部显示当前草稿；确认 emit `confirm(url or '')` 后再 emit `close`；取消只 emit `close`。
- [x] **Step 4：确认绿。**

### Task 4：头像字段改成「常用 + 更多」

**Files:**
- Modify: `frontend/src/components/agent/AgentAvatarField.vue`
- Modify: `tests/frontend/test_embed_chat_agent_avatar_contract.py`

- [x] **Step 1：写契约测试。** 断言字段渲染 `visibleQuickPresets`（不是全量 100 个）、「更多」按钮、`ResizeObserver` + 共享数量函数、复用 `AgentAvatarPickerModal`、`isAgentAvatarPresetSelected`、选中项不在常用区时「更多」展示其缩略图；保留上传 / 裁剪 / 继承全局等既有断言。
- [x] **Step 2：确认红。**
- [x] **Step 3：实现。** 常用 12 个按容器宽度收缩；点常用项直接写回 `avatar_url`；弹框确认后写回；「更多」在选中项被收起时显示缩略图并高亮；提示文案沿用真实的 255 字符上限。
- [x] **Step 4：确认绿，并通过 `vue-tsc -b`、模板编译与定点契约测试。**

### Task 5：收尾

- 同步 `tests/CHECKLIST.md` 状态与验证结果。
- 把原型里误写的「地址上限 2048」改为智能体字段真实的 255（全局头像另为 2048），并重建 `prototypes/index.html`。
- 不执行 `git commit`；提醒用户自行运行 `./dev.sh` 验收。
