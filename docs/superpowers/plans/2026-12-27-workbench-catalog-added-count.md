# 工作台组件库当前视图添加次数 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在工作台“添加工作台组件”抽屉中，为每个组件展示当前视图已保留的该类型组件数量。

**Architecture:** 页面通过 `useWorkbenchCatalogCounts(activeView)` 把当前 `widgets` 的纯函数统计封装为响应式计数表，经 prop 传给展示型抽屉；抽屉在每张目录卡片的右下角渲染只读状态标签。计数不写入布局、后端或本地存储。

**Tech Stack:** Vue 3、TypeScript、Vite 7、Tailwind CSS、Node 断言脚本、`@vue/server-renderer`、pytest 前端契约测试。

**项目约束:** 本计划不包含 Git 提交步骤；按仓库约定，提交由用户自行决定。

---

### Task 1: 按类型统计当前视图组件

**Files:**
- Create: `frontend/src/utils/workbenchCatalogCounts.ts`
- Create: `tests/frontend/workbench_catalog_added_count.mjs`
- Create: `tests/frontend/test_workbench_catalog_added_count_contract.py`

- [x] **Step 1: 写纯函数行为测试**

创建 `tests/frontend/workbench_catalog_added_count.mjs`：

```js
import assert from 'node:assert/strict'
import { countWorkbenchWidgetsByType } from '../../frontend/src/utils/workbenchCatalogCounts.ts'

assert.deepEqual(countWorkbenchWidgetsByType([]), {})

const widgets = [
  { id: 'kpi-1', type: 'kpi', title: 'A', span: 3, config: { report_id: 'r1' } },
  { id: 'kpi-2', type: 'kpi', title: 'B', span: 4, config: { report_id: 'r2' } },
  { id: 'notes-1', type: 'notes', title: 'C', span: 4, config: {} },
  { id: 'embed-1', type: 'embed_web', title: 'D', span: 8, config: {} },
]
const before = JSON.stringify(widgets)

assert.deepEqual(countWorkbenchWidgetsByType(widgets), {
  kpi: 2,
  notes: 1,
  embed_web: 1,
})
assert.equal(JSON.stringify(widgets), before)
assert.deepEqual(countWorkbenchWidgetsByType([{ type: 'future_widget' }]), {
  future_widget: 1,
})

console.log('ok workbench catalog added count helpers')
```

创建 `tests/frontend/test_workbench_catalog_added_count_contract.py`：

```python
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
HELPERS_RUNNER = Path(__file__).resolve().parent / "workbench_catalog_added_count.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_workbench_catalog_added_count_helpers_behaviour_via_node():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(HELPERS_RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench catalog added count helpers" in result.stdout
```

- [x] **Step 2: 运行测试确认失败**

Run:

```bash
python -m pytest --confcutdir=tests/frontend tests/frontend/test_workbench_catalog_added_count_contract.py -q
```

Expected: FAIL，Node 报找不到 `frontend/src/utils/workbenchCatalogCounts.ts`。

- [x] **Step 3: 写最小纯函数实现**

创建 `frontend/src/utils/workbenchCatalogCounts.ts`：

```ts
import type { WorkbenchWidget } from "@/types/workbench"

export type WorkbenchWidgetTypeCounts = Partial<Record<WorkbenchWidget["type"], number>>

export function countWorkbenchWidgetsByType(
  widgets: ReadonlyArray<Pick<WorkbenchWidget, "type">>,
): WorkbenchWidgetTypeCounts {
  const counts: WorkbenchWidgetTypeCounts = {}
  for (const widget of widgets) {
    counts[widget.type] = (counts[widget.type] ?? 0) + 1
  }
  return counts
}
```

- [x] **Step 4: 重新运行测试确认通过**

Run:

```bash
python -m pytest --confcutdir=tests/frontend tests/frontend/test_workbench_catalog_added_count_contract.py -q
```

Expected: `1 passed`，输出包含 `ok workbench catalog added count helpers`。

---

### Task 2: 把当前视图计数接到组件库右下角标签

**Files:**
- Create: `frontend/src/composables/useWorkbenchCatalogCounts.ts`
- Modify: `frontend/src/components/workbench/WorkbenchCatalogDrawer.vue:58-99,129-134`
- Modify: `frontend/src/views/PersonalWorkbench.vue:474-478,679-687,846`
- Create: `tests/frontend/workbench_catalog_counts_reactive.mjs`
- Create: `tests/frontend/workbench_catalog_drawer_ssr.cjs`
- Modify: `tests/frontend/test_workbench_catalog_added_count_contract.py`

- [x] **Step 1: 补页面与抽屉展示契约测试**

在 `tests/frontend/test_workbench_catalog_added_count_contract.py` 末尾追加：

```python
def test_workbench_catalog_drawer_counts_only_current_view_widgets():
    page = (ROOT / "frontend/src/views/PersonalWorkbench.vue").read_text(encoding="utf-8")
    drawer = (
        ROOT / "frontend/src/components/workbench/WorkbenchCatalogDrawer.vue"
    ).read_text(encoding="utf-8")

    assert 'from "@/composables/useWorkbenchCatalogCounts"' in page
    assert "const activeViewWidgetCounts = useWorkbenchCatalogCounts(activeView)" in page
    assert ':added-counts="activeViewWidgetCounts"' in page

    assert "addedCounts" in drawer
    assert "props.addedCounts[type] ?? 0" in drawer
    assert "addedCount(item.type)" in drawer
    assert 'data-testid="workbench-catalog-added-count"' in drawer
    assert "未添加" in drawer
    assert "已添加 ${count} 次" in drawer
    assert "仅统计当前视图" in drawer
    assert "text-primary-dark" in drawer
    assert '<span class="sr-only">（仅统计当前视图）</span>' in drawer
```

- [x] **Step 2: 运行契约测试确认失败**

Run:

```bash
python -m pytest --confcutdir=tests/frontend tests/frontend/test_workbench_catalog_added_count_contract.py -q
```

Expected: Node 用例通过，页面/抽屉契约 FAIL，提示缺少计数函数接线或标签。

- [x] **Step 3: 用响应式 composable 生成当前视图计数表并传入抽屉**

创建 `frontend/src/composables/useWorkbenchCatalogCounts.ts`：

```ts
import { computed, type ComputedRef, type Ref } from "vue"
import type { WorkbenchView } from "@/types/workbench"
import {
  countWorkbenchWidgetsByType,
  type WorkbenchWidgetTypeCounts,
} from "../utils/workbenchCatalogCounts.ts"

export function useWorkbenchCatalogCounts(
  activeView: Readonly<Ref<WorkbenchView>>,
): ComputedRef<WorkbenchWidgetTypeCounts> {
  return computed(() => countWorkbenchWidgetsByType(activeView.value.widgets))
}
```

在 `frontend/src/views/PersonalWorkbench.vue` 的 composable import 区增加：

```ts
import { useWorkbenchCatalogCounts } from "@/composables/useWorkbenchCatalogCounts"
```

在 `const catalogOpen = ref(false)` 后增加：

```ts
const activeViewWidgetCounts = useWorkbenchCatalogCounts(activeView)
```

把抽屉调用改为：

```vue
<WorkbenchCatalogDrawer
  :visible="catalogOpen"
  :added-counts="activeViewWidgetCounts"
  @close="catalogOpen = false"
  @select="onSelectCatalogType"
/>
```

- [x] **Step 4: 在目录卡片右下角渲染状态标签**

在 `frontend/src/components/workbench/WorkbenchCatalogDrawer.vue` 增加 `import type { WorkbenchWidgetTypeCounts } from "@/utils/workbenchCatalogCounts"`，并把 props 改为：

```ts
const props = defineProps<{
  visible: boolean
  addedCounts: WorkbenchWidgetTypeCounts
}>()
```

在 `categoryIcon` 前增加：

```ts
function addedCount(type: WorkbenchWidgetType): number {
  return props.addedCounts[type] ?? 0
}

function addedCountLabel(type: WorkbenchWidgetType): string {
  const count = addedCount(type)
  return count > 0 ? `已添加 ${count} 次` : "未添加"
}
```

把目录卡片右侧按钮包成上下结构，下面增加只读标签：

```vue
<div class="flex shrink-0 flex-col items-end justify-between gap-2 self-stretch">
  <button
    type="button"
    class="shrink-0 rounded-lg bg-primary px-2.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover"
    @click="$emit('select', item.type)"
  >
    {{ item.needsConfig ? "配置并添加" : "+ 添加" }}
  </button>
  <span
    class="whitespace-nowrap rounded-full border px-2 py-0.5 text-[10.5px] font-semibold"
    :class="
      addedCount(item.type) > 0
        ? 'border-primary/20 bg-primary/10 text-primary-dark dark:border-primary/30 dark:bg-primary/15 dark:text-primary-bright'
        : 'border-gray-200 bg-gray-50 text-gray-500 dark:border-gray-700 dark:bg-gray-800/70 dark:text-gray-400'
    "
    :title="`仅统计当前视图，${addedCountLabel(item.type)}`"
    data-testid="workbench-catalog-added-count"
  >
    {{ addedCountLabel(item.type) }}
    <span class="sr-only">（仅统计当前视图）</span>
  </span>
</div>
```

- [x] **Step 5: 运行定向测试与类型检查**

Run:

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_workbench_catalog_added_count_contract.py -q
```

Expected: `4 passed`（纯函数、页面/抽屉契约、响应式计数、真实 SSR 渲染）。

```bash
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_personal_workbench_contract.py -q -k 'not focus_configuration_reads_the_target_widget_state'
```

Expected: `40 passed, 1 deselected`。被排除的 `focusDurationBaseline` 失败来自本轮之前
已有且与本轮无关的未提交改动；本轮改动前该断言与页面就已不一致。

Run:

```bash
node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b
```

Working directory: `frontend`。Expected: exit 0，无 TypeScript 错误。

不运行前后端全量测试。

### 审查补强

- `tests/frontend/workbench_catalog_counts_reactive.mjs` 用真实 Vue `ref/computed`
  驱动 `useWorkbenchCatalogCounts`，覆盖当前视图计数、非当前视图不污染、添加、
  复制、删除、撤销/重做和切换视图。
- `tests/frontend/workbench_catalog_drawer_ssr.cjs` 真编译 `WorkbenchCatalogDrawer.vue`
  并 SSR 渲染空计数与 `{kpi:2, notes:1}`，断言 21 个标签的文案、颜色状态与
  `sr-only` 的“仅统计当前视图”说明。
- 正数标签浅色文字改用 `text-primary-dark` 满足正文对比度；深色沿用
  `text-primary-bright`。保留 `title`，并用 `sr-only` 文本让读屏器稳定获得范围说明。

---

## 自查

- 口径：composable 只读取 `activeView.value.widgets`，在编辑态会跟随本地布局、撤销/重做和视图切换更新。
- 展示：0 为“未添加”，正整数为“已添加 N 次”；标签在右侧操作按钮下方右对齐，不参与点击。
- 兼容：唯一调用方补齐 `addedCounts` prop；不新增后端、布局协议或持久化字段。
- 测试：Node 纯函数覆盖空列表、同类型多张、多类型、不修改原数组与未知类型；响应式测试覆盖编辑、撤销/重做与切视图；真实 SSR 覆盖 0/正数标签与可访问说明。

## 执行记录

- 新增契约测试 4 条通过（纯函数、页面/抽屉契约、响应式计数、真实 SFC 编译 + SSR 渲染）。
- `vue-tsc -b` 通过；`compile_vue_templates.cjs` 检查 433 个单文件组件无问题。
- 既有 `test_personal_workbench_contract.py`：排除本轮之前已存在且与本轮无关的
  `focus_configuration_reads_the_target_widget_state` 失败项后，40 条通过。
