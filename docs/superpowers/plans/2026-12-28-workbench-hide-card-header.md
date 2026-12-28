# 工作台卡片隐藏头部 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 按原型方案 A，为每张工作台卡片提供单卡“隐藏卡片头部”设置：默认显示，隐藏整条卡头，编辑态控制条保留。

**Architecture:** 在 `WorkbenchWidget` 加可选顶层布尔 `hide_header`，不新增数据库迁移；后端现有布局/模板归一化统一透传，前端恢复校验接受布尔值。配置抽屉通用「卡片外观」区用现有 `Switch` 绑定该字段，21 个标准 Widget 及 3 类聚合组件按同一字段隐藏自己的标题栏；Canvas 只负责把字段传给聚合组件并保留编辑控制条。

**Tech Stack:** Vue 3、TypeScript、Tailwind CSS、FastAPI 布局归一化、pytest 契约测试、Node 纯函数测试。

**约束:** 不执行 Git 提交。原型/实现阶段已由用户确认“方案 A 落地”；不执行 `./dev.sh`，不跑前后端全量。

---

### Task 1: 后端透传 `hide_header`

**Files:**
- Modify: `app/services/workbench_layout_service.py`（widget 归一化，约 526–546 行）
- Test: `tests/api/portal/test_workbench_layout_api.py`、`tests/api/portal/test_workbench_template_api.py`

- [x] **Step 1: 写失败测试**

在 `test_workbench_layout_api.py` 增加归一化测试，构造至少：

```python
{"id": "w1", "type": "embed_web", "title": "A", "span": 8, "hide_header": True, "config": {}}
{"id": "w2", "type": "notes", "title": "B", "span": 4, "hide_header": True, "config": {}}
{"id": "w3", "type": "attention", "title": "C", "span": 8, "hide_header": True, "config": {}}
{"id": "w4", "type": "kpi", "title": "D", "span": 4, "hide_header": False, "config": {}}
{"id": "w5", "type": "kpi", "title": "E", "span": 4, "hide_header": "yes", "config": {}}
{"id": "w6", "type": "kpi", "title": "F", "span": 4, "hide_header": 1, "config": {}}
```

断言 true 组输出 `hide_header is True`，false/字符串/数字不出现在输出 dict；机内可顺手断言圆整后的字段总数不意外。模板测试用 `normalize_and_validate_template_widgets` 或现有 helper 复验 `True` 透传。

- [x] **Step 2: 运行测试确认红灯**

```bash
.venv/bin/python -m pytest --confcutdir=tests/api/portal tests/api/portal/test_workbench_layout_api.py tests/api/portal/test_workbench_template_api.py -q -k 'hide_header or height_px or normalize_template'
```

Expected: 新测试失败，归一化结果缺少 `hide_header`。

- [x] **Step 3: 写最小实现**

`normalize_and_validate_layout` 的 `item_payload` 构造后：

```python
if raw_widget.get("hide_header") is True:
    item_payload["hide_header"] = True
```

只接受显式布尔 `True`，缺省/false/其他类型不落字段。

- [x] **Step 4: 复跑测试确认绿灯**

同上命令，Expected: 相关测试通过。

---

### Task 2: 前端类型、恢复校验与配置抽屉

**Files:**
- Modify: `frontend/src/types/workbench.ts:217-225`
- Modify: `frontend/src/utils/workbenchLayoutRestore.ts:57-67`
- Modify: `frontend/src/components/workbench/WorkbenchWidgetConfigDrawer.vue`（通用字段区约 37–60 行，import Switch，draft 初始化约 1722 行）
- Test: `tests/frontend/test_personal_workbench_contract.py`

- [x] **Step 1: 写失败契约测试**

追加测试断言：

- `WorkbenchWidget` 接口含 `hide_header?: boolean`。
- `workbenchLayoutRestore.ts` 对 `hide_header` 存在且非布尔时报错。
- 配置抽屉模板含 `卡片外观`、`隐藏卡片头部`、`Switch`、`v-model="draft.hide_header"`（或等价精确绑定），并存在 `只影响当前卡片` 提示；旧「隐藏卡片地址副条」文案不变。
- draft copy 时把 `copy.hide_header = copy.hide_header === true` 归一化，避免 Switch 接收 undefined 触发 prop 警告。
- 保存仍然 `emit("save", targetDraft)`，不改现有提交流程。

Run:

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_personal_workbench_contract.py -q -k hide_header
```

Expected: FAIL（源码还没有这些内容）。

- [x] **Step 2: 类型与恢复校验实现**

`WorkbenchWidget` 增加：

```ts
/** 只隐藏当前卡片的标题栏，不隐藏编辑态控制条 */
hide_header?: boolean
```

`validateWorkbenchViewsForRestore` 在 height 校验附近加：

```ts
if (widget.hide_header !== undefined && typeof widget.hide_header !== "boolean") {
  return `视图「${view.name}」的组件头部显示设置无效`
}
```

- [x] **Step 3: 配置抽屉实现**

在 script 引入 `Switch`。在标题/宽度之后、嵌入设置之前插入通用「卡片外观」区：蓝色浅底/边框的 `div`，标题 +「只影响当前卡片」提示，正文「隐藏卡片头部（标题栏）」与描述，右侧复用 `Switch`：

```vue
<Switch
  v-model="draft.hide_header"
  aria-labelledby="workbench-hide-header-label"
  aria-describedby="workbench-hide-header-help"
/>
```

并在初始化 `const copy` 后设置 `copy.hide_header = copy.hide_header === true`。保留现有「隐藏卡片地址副条」的 checkbox 不动。描述明确会隐藏图标/标题/标签/头部操作，编辑态控制条仍保留。

- [x] **Step 4: 复跑契约测试**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_personal_workbench_contract.py -q -k hide_header
```

Expected: PASS。

---

### Task 3: 所有卡片按字段隐藏头部

**Files:**
- Modify: `frontend/src/components/workbench/WorkbenchCanvas.vue`（给 `attention` / `feed` / `resources` 传 `:hide-header="widget.hide_header"`；编辑控制条加隐藏状态 chip）
- Modify 21 个 `frontend/src/components/workbench/Workbench*Widget.vue`：给头部容器加 `v-if="!widget.hide_header"`；`WorkbenchQuickAskWidget.vue` 额外给 `WorkbenchAgents` 传 `:hide-header="widget.hide_header"`。
- Modify: `WorkbenchAttentionBundle.vue`、`WorkbenchFeed.vue`、`WorkbenchResourceGrid.vue`：增加 `hideHeader?: boolean` prop，并在头部容器用 `v-if="!hideHeader"`。
- Modify: `WorkbenchAttention.vue`、`WorkbenchRunning.vue`、`WorkbenchAgents.vue`：增加 `hideHeader?: boolean` prop，并在头部容器用 `v-if="!hideHeader"`。
- Modify: `WorkbenchKpiWidget.vue` / `WorkbenchNotesWidget.vue` / `WorkbenchQuickLinksWidget.vue`：头部移除后正文补顶部内边距（条件 class）。
- Test: `tests/frontend/test_personal_workbench_contract.py`（可新建 `tests/frontend/test_workbench_hide_header_contract.py`）

- [x] **Step 1: 写失败契约测试**

契约测试应检查：

1. `WorkbenchCanvas.vue` 给 `WorkbenchAttentionBundle`、`WorkbenchFeed`、`WorkbenchResourceGrid` 的调用都带 `:hide-header="widget.hide_header"`；编辑条含「头部已隐藏」条件提示。
2. 对 21 个标准 `Workbench*Widget.vue`：每个文件的根头部容器表达式含 `v-if="!widget.hide_header"`，且仍含 `<h2`（防止只删标题不关整条）。
3. 聚合/子组件 `WorkbenchAttentionBundle.vue`、`WorkbenchFeed.vue`、`WorkbenchResourceGrid.vue`、`WorkbenchAttention.vue`、`WorkbenchRunning.vue`、`WorkbenchAgents.vue` 都声明 `hideHeader?: boolean` 并在头部容器使用 `!hideHeader`。
4. 抽 3 个没有下边距的组件，断言其条件补 padding 的 `hide_header` class 存在。

Run:

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_workbench_hide_header_contract.py -q
```

Expected: FAIL（目前没有这些绑定）。

- [x] **Step 2: 给 21 个 Widget 的卡头加排除条件**

按已验证的表头定位逐个加 `v-if="!widget.hide_header"`。注意 `WorkbenchQuickAskWidget` 的头部包在带有 `showInput` 的 section 内的 `mb-2 flex ...` div；Wrap 这个 div。其余 20 个头部均为根 `section` 下的第一个直接子元素（`header` 或 `div`）。具体：

- `WorkbenchAccessRequestsWidget.vue:3`（header）
- `WorkbenchConnectorHealthWidget.vue:3`
- `WorkbenchEmbedWebWidget.vue:4`
- `WorkbenchFavoritesWidget.vue:3`（header）
- `WorkbenchFocusCountdownWidget.vue:3`
- `WorkbenchInboxWidget.vue:3`
- `WorkbenchKbSearchWidget.vue:3`
- `WorkbenchKpiWidget.vue:3`
- `WorkbenchMarkdownNoteWidget.vue:3`
- `WorkbenchMemoryPinWidget.vue:3`
- `WorkbenchMetricAlertWidget.vue:3`
- `WorkbenchMultiKpiWidget.vue:3`
- `WorkbenchNotesWidget.vue:3`
- `WorkbenchQuickAskWidget.vue:7`
- `WorkbenchQuickLinksWidget.vue:3`
- `WorkbenchReportChartWidget.vue:3`
- `WorkbenchScenarioLauncherWidget.vue:3`
- `WorkbenchTaskRunnerWidget.vue:3`
- `WorkbenchTeamRecentWidget.vue:3`（header）
- `WorkbenchTokenQuotaWidget.vue:3`
- `WorkbenchWorkspaceRecentWidget.vue:3`

- [x] **Step 3: 给聚合组件接线**

在 `WorkbenchCanvas.vue` 三个分支加：

```vue
:title="widget.title || '待处理与运行态'"`（已有，无需改）
:hide-header="widget.hide_header"
```

`WorkbenchAttentionBundle` / `WorkbenchFeed` / `WorkbenchResourceGrid` 在 props 类型加 `hideHeader?: boolean` 并按上给头部容器加 `v-if="!hideHeader"`；`WorkbenchAttentionBundle.vue` 把 `:hide-header="hideHeader"` 传给 `WorkbenchAttention`、`WorkbenchRunning`。`WorkbenchQuickAskWidget.vue` 把 `:hide-header="widget.hide_header"` 传给 `WorkbenchAgents`。

`WorkbenchAttentionBundle` 需隐藏三个地方：空态卡头、`WorkbenchAttention`、`WorkbenchRunning` 的标题栏；`WorkbenchNextScheduled` 无头不变。`WorkbenchFeed` 只隐藏顶栏标题 wrapper，筛选条保留；`WorkbenchResourceGrid` 隐藏标题行。

- [x] **Step 4: 补足顶部留白与 Canvas 提示**

Kpi 正文 `px-3.5 pb-3` 加 `:class="widget.hide_header ? 'pt-3' : ''"`；Notes / QuickLinks 的正文 `pt-1` 换成 `:class="widget.hide_header ? 'pt-3' : 'pt-1'"`（保留原 px/pb 类）。`WorkbenchCanvas` 编辑控制条在配置齿轮旁增加只在 `widget.hide_header` 时显示的「头部已隐藏」chip（不可点击，`title` 写明可在配置组件中恢复）。

- [x] **Step 5: 复跑定向测试**

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_workbench_hide_header_contract.py tests/frontend/test_personal_workbench_contract.py -q
```

Expected: 新契约和现有工作台契约全通过。

---

### Task 4: 最终验证与记录

- [x] 运行后端定向（layout + template）与前端定向（hide-header + personal workbench + next widgets）测试，记录精确 passed 数。
- [x] 运行 `node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`（cwd `frontend`），exit 0。
- [x] 运行 `node tests/frontend/compile_vue_templates.cjs`，确认无模板编译问题。
- [x] 运行 `git diff --check`。
- [x] 若需要，回填 `tests/CHECKLIST.md` 与计划勾选；不 commit、不跑全量、不跑 `./dev.sh`。

---

## 核对边界

- 默认 `false`：没有任何 `hide_header` 的历史布局、预设、模板、新建卡片全部保持现状。
- 复制卡片/模板/导出导入/撤销重做：随 JSON 透传，不新增按钮或表字段。
- 编辑态：Canvas 灰色控制条永远不受影响；隐藏后齿轮仍有配置入口，chip 提供状态提示。
- 隐藏会同时移除该卡片头部刷新/全屏/外链等操作，这是方案 A 的明确取舍；可进入编辑态恢复。正文导航类控件（如最近活动筛选、工作空间页签）不随标题头隐藏。

---

## 执行记录（2026-12-28）

- 后端：`tests/api/portal/test_workbench_layout_api.py` + `test_workbench_template_api.py` **51 passed**；覆盖显式 `true` 透传、`false`/字符串/数字忽略、布局保存回读与模板归一化。
- 前端：`tests/frontend -k workbench` **108 passed / 1 skipped / 6895 deselected**；其中新增静态契约 6 条、真渲染契约 9 条（KPI、快捷提问及常用助手、待处理空态/有数据子卡片、最近活动筛选保留、工作空间页签、Markdown 便签、多指标提示）。
- 类型与模板：`node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`（cwd `frontend`）exit 0；`node tests/frontend/compile_vue_templates.cjs` **436 SFC / 0 problems**。
- 不新增表结构或迁移；不执行 Git 提交；不跑前后端全量、不执行 `./dev.sh`。

## Review 收口（2026-12-28）

- 独立 Review 复核后确认并修复三处用户可见问题：① `workspace_recent` 隐藏头部后「我的分享 / 工作区文件」页签消失，另一半内容只能改配置才能看到 → 隐藏时保留紧凑页签栏；② `markdown_note` 头部隐藏会使「编辑 / 保存预览」入口消失，若刚好处于正文编辑态会卡住，空态文案还指向不存在的右上角按钮 → 隐藏生效时自动保存当前草稿并退出正文编辑态，空态改为说明从「自定义工作台」恢复头部后编辑；③ `multi_kpi` 未绑定项仍写「点击右上角配置」 → 隐藏头部时改为提示进入编辑模式配置。
- 同时修掉一个状态细节：配置抽屉打开时不再把缺失/关闭的 `hide_header` 强制写成 `false`，关闭开关直接删除字段，避免只点「应用配置」也产生假脏状态或撤销步骤。
- Review 后复跑：后端 layout + template **51 passed**；前端 `tests/frontend -k workbench` **108 passed / 1 skipped / 6895 deselected**；`vue-tsc -b` exit 0；`compile_vue_templates.cjs` **436 SFC / 0 problems**；`git diff --check` 无告警。仍未跑全量、未执行 `./dev.sh`、未提交 Git。
