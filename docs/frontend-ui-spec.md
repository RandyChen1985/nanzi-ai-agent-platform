# 前端 UI 规范

> 适用范围：nanzi-ai-agent-platform 前端（Vue 3 + Tailwind CSS）。  
> 所有新页面、新组件必须遵循本规范，以保证视觉和交互的一致性。  
> 更新日期：2026-11-22

---

## 目录

1. [技术栈约定](#1-技术栈约定)
2. [颜色系统](#2-颜色系统)
3. [字体与排版](#3-字体与排版)
4. [间距与圆角](#4-间距与圆角)
5. [组件规范](#5-组件规范)
   - 5.1 卡片
   - 5.2 状态徽章
   - 5.3 标签页（Tab）
   - 5.4 按钮
   - 5.5 输入框
   - 5.6 表格
   - 5.7 侧边抽屉
   - 5.8 模态框
6. [布局规范](#6-布局规范)
7. [状态反馈规范](#7-状态反馈规范)
8. [Toast 通知](#8-toast-通知)
9. [暗色模式](#9-暗色模式)
10. [图标规范](#10-图标规范)
11. [无障碍规范](#11-无障碍规范)
12. [层叠顺序（z-index）](#12-层叠顺序z-index)

---

## 1. 技术栈约定

| 项目 | 规定 |
|---|---|
| 框架 | Vue 3，全部使用 `<script setup>` Composition API，禁止使用 Options API |
| 样式 | Tailwind CSS v3，`darkMode: 'class'`，不写裸 CSS，特殊情况用 `@apply` 或 `<style scoped>` |
| 路由 | Vue Router 4，页面路由均在 `/dashboard/*` 下，路由懒加载 |
| 请求 | 统一使用 `src/utils/axios.ts` 封装，不直接用 `fetch` |
| 状态 | 局部状态用 `ref` / `computed`，跨组件用 `composables/`，禁止引入额外状态库 |

---

## 2. 颜色系统

### 2.1 自定义 Token（`tailwind.config.js`）

| Token | 色值 | 用途 |
|---|---|---|
| `primary` | `#1677ff` | 主操作按钮、active tab 下划线、focus ring |
| `primary.hover` | `#4096ff` | 主按钮 hover 态 |
| `primary.active` | `#0958d9` | 主按钮 pressed 态 |
| `sidebar` | `#0b0f19` | 左侧边栏背景（暗色主题） |
| `sidebar.light` | `#131b2e` | 侧边栏 hover 行（暗色主题） |
| `sidebar.border` | `rgba(255,255,255,0.06)` | 侧边栏分隔线（暗色主题） |

### 2.2 语义色角色

整个系统用「灰色打底、语义色点缀」的原则，颜色只出现在有语义目的时。

| 语义角色 | 亮色类 | 暗色类 | 典型场景 |
|---|---|---|---|
| **主操作 / 信息** | `bg-blue-600 text-white` / `text-blue-600` | `dark:bg-blue-500` | 主按钮、active tab、链接 |
| **成功 / 已启用** | `bg-emerald-50 text-emerald-700` | `dark:bg-emerald-950/40 dark:text-emerald-300` | 「已发布」「运行中」badge、成功 toast |
| **警告 / 待处理** | `bg-amber-50 text-amber-700` | `dark:bg-amber-950/40 dark:text-amber-200` | 「待审核」「草稿」badge、警告 toast |
| **危险 / 错误** | `bg-rose-50 text-rose-700` | `dark:bg-rose-950/40 dark:text-rose-300` | 「失败」「已停用」badge、错误 toast、危险操作按钮 |
| **中性 / 未激活** | `bg-gray-100 text-gray-500` | `dark:bg-gray-800 dark:text-gray-400` | 未选中 tab badge、辅助标签 |
| **管理/审核（靛蓝）** | `bg-indigo-50 text-indigo-700 border-indigo-200` | — | 审核面板、管理员专属视图 |
| **已发布管理（紫色）** | `bg-purple-100 text-purple-700 border-purple-200` | — | 已发布版本管理面板 |

### 2.3 应用图标 Tone（AppCenter）

图标底色只使用以下四种，配合 `iconBg` class map 使用：

| tone | 亮色 | 暗色 |
|---|---|---|
| `blue` | `bg-blue-50 text-blue-600` | `dark:bg-blue-950/50 dark:text-blue-400` |
| `emerald` | `bg-emerald-50 text-emerald-600` | `dark:bg-emerald-950/50 dark:text-emerald-400` |
| `amber` | `bg-amber-50 text-amber-600` | `dark:bg-amber-950/50 dark:text-amber-400` |
| `slate` | `bg-slate-100 text-slate-600` | `dark:bg-slate-800 dark:text-slate-300` |

### 2.4 状态 Badge 色

**应用中心状态：**

| 状态 | 类名 |
|---|---|
| `可用` | `bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300` |
| `示意` | `bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300` |
| `占位` / `停用` | `bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400` |
| `草稿` | `bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300` |

**事件状态：**

| 状态 | 类名 |
|---|---|
| `failed` | `bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300` |
| `queued` / `dispatching` | `bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200` |
| `dispatched` | `bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300` |
| 其他 / 默认 | `bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300` |

---

## 3. 字体与排版

### 3.1 页面标题层级

| 层级 | 类名 | 场景 |
|---|---|---|
| H1 页面主标题 | `text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100` | 每个视图最顶部的页面名称 |
| H1 嵌入式（偏小） | `text-xl font-bold tracking-normal text-gray-900` | 个人中心等嵌入式面板 |
| H2 区块标题 | `text-lg font-bold text-gray-900` | 面板内的区块标题 |
| H3 抽屉分区标签 | `text-[11px] font-bold uppercase tracking-wider text-gray-400` | 抽屉内 section 小标题 |
| H3 分割面板副标题 | `text-base font-bold text-gray-900` | 左右分屏的右侧详情标题 |

### 3.2 正文文本

| 用途 | 类名 |
|---|---|
| 主正文 | `text-sm text-gray-700 dark:text-gray-300` |
| 次要说明 / 副标题 | `text-sm text-gray-500 dark:text-gray-400` |
| 页面副标题（标题下方紧跟） | `mt-0.5 text-sm text-gray-500 dark:text-gray-400` |
| 抽屉正文（宽松行距） | `text-[13px] leading-relaxed text-gray-700 dark:text-gray-300` |
| 小字说明 | `text-xs text-gray-500` |
| 超小字 | `text-[11px] text-gray-500` |
| 单行截断 | `truncate` |
| 两行截断（卡片描述） | `line-clamp-2` |

### 3.3 等宽字体（ID、路径、代码）

```
font-mono text-xs text-gray-500
font-mono text-[11px] text-gray-400
font-mono text-[10px] text-gray-400
```

### 3.4 表头

```
text-[11px] font-semibold uppercase tracking-wider text-gray-400
```

---

## 4. 间距与圆角

### 4.1 页面内容区外边距

```
p-0 sm:px-4 sm:pt-2.5 sm:pb-4 md:px-6 md:pt-3 md:pb-6 lg:px-8 lg:pt-3.5 lg:pb-6
```

特殊全出血路由（AIChat、PersonalCenter 等）：`p-0`

### 4.2 垂直间距

| 场景 | 类名 |
|---|---|
| 视图内各主块间距 | `space-y-4` 或 `space-y-5` |
| 卡片网格间距 | `gap-3` |
| Header flex 行间距 | `gap-3` |
| 筛选 chip 组 | `gap-1.5` |
| 侧边栏菜单项 | `space-y-0.5` 或 `space-y-1` |
| 抽屉内各区块 | `space-y-5` |
| Toast 堆叠 | `gap-2.5` |

### 4.3 组件内边距

| 组件 | 内边距 |
|---|---|
| 卡片 / 面板 | `p-4` 或 `p-5` |
| 表格单元格 | `px-4 py-3` |
| 抽屉 header / body / footer | `px-5 py-4` |
| 模态框 body | `p-4 sm:p-6` |
| 模态框 header / footer | `px-4 py-3.5 sm:px-6 sm:py-4` / `px-4 py-3` |

### 4.4 圆角规范

| 组件 | 圆角 |
|---|---|
| 卡片、面板容器 | `rounded-xl` 或 `rounded-2xl` |
| 主操作按钮 | `rounded-lg` |
| 状态 badge（胶囊型） | `rounded-full` |
| 状态 badge（标签型） | `rounded-md` |
| 模态框 | `rounded-2xl` |
| 输入框 | `rounded-lg` |
| 卡片内图标容器 | `rounded-xl` |
| 侧边栏导航项 | `rounded-lg` 或 `rounded-[11px]` |
| Toast | `rounded-2xl` |

---

## 5. 组件规范

### 5.1 卡片

用于应用中心等网格展示场景，使用 `<button>` 实现可点击效果：

```html
<button
  type="button"
  class="group relative flex items-start gap-3 rounded-xl border border-gray-200 bg-white p-4 text-left shadow-xs transition-all hover:border-blue-200 hover:shadow-md dark:border-gray-700 dark:bg-gray-900/40 dark:hover:border-blue-700"
>
  <!-- 图标 -->
  <span class="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl {tone-iconBg}">
    <!-- SVG icon -->
  </span>

  <!-- 文本内容 -->
  <div class="min-w-0 flex-1">
    <div class="flex flex-wrap items-center gap-1.5">
      <span class="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">名称</span>
      <!-- 状态 badge -->
    </div>
    <p class="mt-1 line-clamp-2 text-[12px] leading-relaxed text-gray-500 dark:text-gray-400">描述</p>
    <!-- 分类、能力标签 -->
  </div>

  <!-- 悬停显示的操作按钮（如图钉） -->
  <span class="absolute right-2 top-2 opacity-0 transition-opacity group-hover:opacity-100">
    <!-- 操作 -->
  </span>
</button>
```

**选中态**：`border-blue-300 ring-2 ring-blue-100 dark:border-blue-600 dark:ring-blue-900/40`

### 5.2 状态徽章

**胶囊型**（用于 tab 计数、运行状态）：

```html
<span class="rounded-full px-1.5 py-0.5 text-[10px] font-semibold {语义色}">标签文字</span>
```

**标签型**（用于分类、能力标签）：

```html
<span class="rounded-md px-1.5 py-0.5 text-[11px] {语义色}">标签文字</span>
```

**运行状态 badge（带指示点）**：

```html
<span class="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium {语义色}">
  <span class="h-1.5 w-1.5 rounded-full bg-current" />
  运行中
</span>
```

### 5.3 标签页（Tab）

平台内使用三种形态，**不同层级使用不同形态，同一层级禁止混用**：

#### 形态一：下划线 Tab（工作台主视图切换，最高层级）

```html
<div class="flex items-center overflow-x-auto border-b border-gray-200 dark:border-gray-700 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
  <button
    type="button"
    class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:gap-2 sm:px-4 sm:text-sm"
    :class="active ? 'border-blue-600 text-blue-600' : 'border-transparent text-gray-500 hover:text-gray-700'"
  >
    <!-- SVG icon -->
    Tab 名称
    <span class="ml-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-semibold {active ? 激活色 : 中性色}">{{ count }}</span>
  </button>
</div>
```

active 色随语义而定：全局技能=`blue`、个人技能=`emerald`、待审核=`indigo`、已发布=`purple`。

#### 形态二：胶囊分段控制器（视图切换、排序选项）

```html
<div class="flex shrink-0 select-none items-center gap-0.5 rounded-lg border border-gray-300 bg-gray-200/60 p-0.5">
  <button
    type="button"
    class="rounded-md px-2.5 py-1.5 text-xs font-medium"
    :class="active ? 'border border-gray-200 bg-white text-blue-600 shadow-sm' : 'text-gray-500 hover:bg-gray-200 hover:text-gray-800'"
  >
    选项
  </button>
</div>
```

#### 形态三：侧边栏竖向导航（分类筛选，三级）

```html
<button
  type="button"
  class="flex w-full items-center justify-between rounded-lg px-3 py-2 text-sm transition-colors"
  :class="active ? 'bg-blue-50 font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
                 : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800'"
>
  <span class="flex items-center gap-2 min-w-0">
    <!-- SVG icon -->
    <span class="truncate">分类名</span>
  </span>
  <span class="ml-1 shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold {active ? 激活色 : 中性色}">{{ count }}</span>
</button>
```

移动端（`md:hidden`）降级为 **圆角 chip**（见下方筛选 chip 规范）。

#### 形态四：筛选 Chip（移动端导航降级 / 次级筛选）

```html
<button
  type="button"
  class="rounded-full px-2.5 py-1 text-xs font-medium transition-colors"
  :class="active ? 'bg-blue-50 text-blue-700 ring-1 ring-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:ring-blue-900'
                 : 'bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300'"
>
  {{ label }} <span class="ml-1 text-[10px] opacity-70">{{ count }}</span>
</button>
```

### 5.4 按钮

#### 主按钮（蓝色 Solid）

```html
<button type="button" class="inline-flex items-center rounded-lg bg-blue-600 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50">
  操作名称
</button>
```

#### 次要按钮（描边）

```html
<button type="button" class="inline-flex items-center rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800">
  次要操作
</button>
```

#### Ghost 按钮（无边框，用于内联操作）

```html
<button type="button" class="rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800">
  操作
</button>
```

#### 危险按钮（描边红色）

```html
<button type="button" class="rounded-lg border border-red-200 px-3 py-1.5 text-xs font-semibold text-red-600 hover:bg-red-50">
  下架 / 删除
</button>
```

#### 图标按钮（正方形）

```html
<button type="button" aria-label="刷新" class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-gray-200 bg-white text-gray-600 hover:bg-gray-50 active:scale-95">
  <!-- SVG icon h-4 w-4 -->
</button>
```

#### 暗色 CTA 按钮（抽屉打开操作，高对比）

```html
<button type="button" class="inline-flex items-center justify-center rounded-lg bg-gray-900 px-3 py-2 text-sm font-semibold text-white hover:bg-gray-800 disabled:cursor-not-allowed disabled:bg-gray-300 dark:bg-gray-100 dark:text-gray-900">
  打开应用
</button>
```

#### 通用规则

- 禁用态：`disabled:opacity-50 disabled:cursor-not-allowed`
- 按压反馈：图标按钮用 `active:scale-95`，主按钮用 `active:scale-[0.98]`
- 加载态：按钮内插入 `animate-spin` SVG 转圈图标

### 5.5 输入框

#### 搜索框（带前置图标）

```html
<label class="relative block">
  <span class="sr-only">搜索</span>
  <svg class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" .../>
  <input
    type="search"
    placeholder="搜索..."
    class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
  />
</label>
```

#### 普通文本输入框

```html
<input
  type="text"
  class="w-full rounded-lg border border-gray-300 bg-white py-2.5 px-3 text-sm shadow-sm transition-all focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
/>
```

#### 错误态

在 class 中追加：`border-rose-300 focus:border-rose-400 focus:ring-rose-100`

错误提示：`<p class="mt-1 text-xs text-rose-600 dark:text-rose-400">错误说明</p>`

### 5.6 表格

```html
<div class="overflow-x-auto rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-700 dark:bg-gray-950/40">
  <table class="min-w-full divide-y divide-gray-100 dark:divide-gray-800 text-sm text-left">
    <thead class="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
      <tr>
        <th class="px-4 py-3">列名</th>
      </tr>
    </thead>
    <tbody class="divide-y divide-gray-100 dark:divide-gray-800">
      <tr class="text-gray-800 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/40 transition-colors">
        <td class="px-4 py-3">内容</td>
      </tr>
    </tbody>
  </table>
</div>
```

**表格不用于移动端主要布局**，窄屏下应降级为卡片列表（`divide-y` 分隔行布局）。

### 5.7 侧边抽屉

从右侧滑入，使用 `Teleport to="body"` 渲染：

```html
<Teleport to="body">
  <Transition name="app-drawer">
    <div v-if="open" class="fixed inset-0 z-[110] flex justify-end" role="dialog" aria-modal="true" :aria-labelledby="titleId">
      <!-- 遮罩 -->
      <button type="button" class="absolute inset-0 bg-black/30 backdrop-blur-[1px]" aria-label="关闭" @click="$emit('close')" />
      <!-- 抽屉面板 -->
      <aside class="relative flex h-full w-full max-w-md flex-col border-l border-gray-200 bg-white shadow-2xl dark:border-gray-700 dark:bg-gray-900">
        <!-- Header：px-5 py-4 border-b -->
        <!-- Body：flex-1 space-y-5 overflow-y-auto px-5 py-4 -->
        <!-- Footer：flex gap-2 border-t px-5 py-3 -->
      </aside>
    </div>
  </Transition>
</Teleport>
```

**入场动画**（`<style scoped>`）：

```css
.app-drawer-enter-active aside,
.app-drawer-leave-active aside {
  transition: transform 0.2s ease;
}
.app-drawer-enter-from aside,
.app-drawer-leave-to aside {
  transform: translateX(100%);
}
.app-drawer-enter-active,
.app-drawer-leave-active { transition: opacity 0.18s ease; }
.app-drawer-enter-from,
.app-drawer-leave-to { opacity: 0; }
```

### 5.8 模态框

优先使用全局 `Modal.vue` 组件（`src/components/Modal.vue`），通过 `useConfirm()` 触发确认框。

#### 确认框（`ConfirmModal`）规范

- 危险操作：图标圆圈 `bg-red-100 text-red-600`，确认按钮红色 Solid
- 普通确认：图标圆圈 `bg-blue-100 text-blue-600`，确认按钮蓝色 Solid
- 警告：图标圆圈 `bg-yellow-100 text-yellow-600`
- 必须支持 `Escape` 关闭、`Enter` 确认键盘快捷键
- 打开时自动 focus 确认按钮

**模态框容器**：

```html
<div class="relative flex max-h-[calc(100dvh-1.5rem)] w-full flex-col overflow-hidden rounded-2xl bg-white shadow-2xl dark:bg-gray-900">
  <!-- Header：shrink-0 border-b border-gray-100 px-4 py-3.5 sm:px-6 bg-gray-50/70 -->
  <!-- Body：min-h-0 flex-1 overflow-y-auto p-4 sm:p-6 -->
  <!-- Footer：shrink-0 border-t border-gray-100 bg-gray-50/90 px-4 py-3 sm:px-6 -->
</div>
```

---

## 6. 布局规范

### 6.1 响应式断点

| 断点 | 前缀 | 大约宽度 | 典型变化 |
|---|---|---|---|
| 移动端默认 | 无 | < 640px | 单列、侧边栏折叠为图标 |
| sm | `sm:` | ≥ 640px | Header 转横排 |
| md | `md:` | ≥ 768px | 显示侧边分类导航 |
| lg | `lg:` | ≥ 1024px | 侧边栏展开为完整宽度 |
| xl | `xl:` | ≥ 1280px | 卡片增列 |
| 2xl | `2xl:` | ≥ 1536px | 卡片最大列数 |

### 6.2 应用 Shell 结构

```
<div class="h-screen flex overflow-hidden" style="height: var(--app-height, 100dvh)">
  <aside>  左侧边栏（lg 以下可折叠收起）</aside>
  <main>   右侧内容区（overflow-y-auto, flex-1）</main>
</div>
```

**侧边栏宽度**：展开 `w-[208px]` ~ `w-[252px]`，折叠 `w-20` ~ `w-[68px]`。  
**移动端**：侧边栏以 `fixed` 定位叠在内容区上方，配合 `z-50` 遮罩 (`z-40`)。

### 6.3 视图页面 Header 结构（所有页面统一）

```html
<header class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
  <div class="min-w-0">
    <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">页面标题</h1>
    <p class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">一句话说明</p>
  </div>
  <!-- 右侧：搜索框 / 操作按钮 -->
</header>
```

### 6.4 侧边导航 + 内容区分屏（AppCenter / 技能工作台风格）

```html
<div class="flex min-h-0 flex-1 gap-5">
  <!-- 宽屏：左侧竖向导航（w-44，隐藏于移动端） -->
  <aside class="hidden w-44 shrink-0 md:flex md:flex-col md:gap-0.5">
    <!-- 导航项列表 -->
  </aside>

  <!-- 移动端：横向 chip（隐藏于宽屏） -->
  <div class="flex flex-wrap gap-1.5 md:hidden">
    <!-- chip 列表 -->
  </div>

  <!-- 内容区 -->
  <div class="min-w-0 flex-1">
    <!-- 卡片网格 / 列表 -->
  </div>
</div>
```

### 6.5 左右分割面板（审核、详情场景）

```html
<div class="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)] xl:grid-cols-[340px_minmax(0,1fr)]">
  <!-- 左：列表 -->
  <!-- 右：详情 -->
</div>
```

### 6.6 应用卡片网格

```html
<div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-3 2xl:grid-cols-4">
  <!-- 卡片 -->
</div>
```

---

## 7. 状态反馈规范

### 7.1 加载态

**行内文字（表格 / 面板内）**：

```html
<div class="py-8 text-center text-sm text-gray-400 dark:text-gray-500">加载中…</div>
```

**整页加载**：

```html
<div class="flex flex-col items-center justify-center py-16">
  <div class="h-10 w-10 animate-spin rounded-full border-4 border-blue-600 border-t-transparent"></div>
  <p class="mt-4 text-sm font-medium text-gray-500">加载说明文字…</p>
</div>
```

**骨架屏**（侧边栏导航）：

```html
<div v-for="i in 8" :key="i" class="h-8 animate-pulse rounded-lg bg-white/[0.06]" />
```

**按钮加载态**：

```html
<button disabled>
  <svg class="animate-spin -ml-1 mr-1 h-4 w-4" .../>
  处理中…
</button>
```

### 7.2 空状态

**有虚线边框**（主要空状态，页面级别）：

```html
<div class="rounded-2xl border border-dashed border-gray-300 bg-gray-50 px-4 py-12 text-center dark:border-gray-700 dark:bg-gray-900/30">
  <p class="text-sm text-gray-500 dark:text-gray-400">暂无数据</p>
  <p class="mt-1 text-xs text-gray-400">引导提示文字</p>
  <!-- 可选：操作按钮 -->
</div>
```

**有图标**（技能列表等列表区域）：

```html
<div class="flex flex-col items-center justify-center min-h-[360px] rounded-lg border border-gray-200 bg-white px-6 shadow-sm">
  <svg class="h-14 w-14 text-gray-300" .../>
  <p class="mt-4 text-sm font-semibold text-gray-500">暂无内容</p>
  <p class="mt-1 text-xs text-gray-400">引导提示</p>
</div>
```

**行内空状态**（面板内部）：

```html
<div class="rounded-xl border border-dashed border-gray-200 py-8 text-center text-sm text-gray-400">
  暂无记录
</div>
```

**占位提示**（等待用户选择时）：

```html
<div class="flex min-h-32 items-center justify-center rounded-xl border border-dashed border-gray-200 text-sm text-gray-400">
  请从左侧选择查看详情
</div>
```

### 7.3 错误态

**行内加载错误横幅**：

```html
<p class="rounded-xl border border-amber-200/80 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-900 dark:border-amber-900/40 dark:bg-amber-950/30 dark:text-amber-100">
  {{ errorMessage }}（已显示本地数据）
</p>
```

---

## 8. Toast 通知

通过 `useToast()` composable 触发，不直接操作组件：

```ts
const { showToast } = useToast()
showToast('操作成功', 'success')   // 'success' | 'warning' | 'error' | 'info'
```

Toast 视觉规范（由 `Toast.vue` / `ToastContainer.vue` 统一实现）：
- 位置：页面顶部居中，`fixed top-6 left-1/2 -translate-x-1/2 z-[100000]`
- 形状：`rounded-2xl border backdrop-blur-xl shadow-lg`，底部进度条自动倒计时
- 颜色：白色半透明底，彩色边框（`emerald` / `amber` / `rose` / `sky`），彩色圆点图标
- 交互：hover 暂停自动消失

---

## 9. 暗色模式

通过 `darkMode: 'class'` 控制，`useAppTheme()` 管理切换与持久化。

**配色配对惯例（逐字段写 dark: 变体，不写通用覆盖）**：

| 亮色 | 暗色 |
|---|---|
| `bg-white` | `dark:bg-gray-900` / `dark:bg-gray-900/40` |
| `bg-gray-50` | `dark:bg-gray-900/30` |
| `border-gray-200` | `dark:border-gray-700` |
| `text-gray-900` | `dark:text-gray-100` |
| `text-gray-500` | `dark:text-gray-400` |
| `hover:bg-gray-100` | `dark:hover:bg-gray-800` |
| `ring-blue-100`（focus） | `dark:ring-blue-900/40` |
| `bg-{color}-50 text-{color}-700`（badge） | `dark:bg-{color}-950/40 dark:text-{color}-300` |

---

## 10. 图标规范

**全部使用内联 SVG，不引入外部图标库。**

### 10.1 标准 SVG 属性

```html
<svg
  class="h-4 w-4"
  fill="none"
  stroke="currentColor"
  viewBox="0 0 24 24"
  aria-hidden="true"
>
  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="..." />
</svg>
```

### 10.2 尺寸规范

| 尺寸类 | 场景 |
|---|---|
| `h-3.5 w-3.5` | Tab 内图标、徽章内小图标、图钉等紧凑场景 |
| `h-4 w-4` | 标准按钮图标、搜索框图标、大部分行内图标 |
| `h-5 w-5` | Toast 状态图标、模态框工具栏按钮 |
| `h-6 w-6` | ConfirmModal 类型图标 |
| `h-14 w-14` | 空状态插图（`text-gray-300`） |

### 10.3 描边规范

| stroke-width | 场景 |
|---|---|
| `2` | 标准操作图标（主流） |
| `1.8` / `1.5` | 轻量装饰图标（帮助按钮、空状态插图） |
| `2.5` | Toast 内图标（需要更清晰） |

### 10.4 无障碍要求

- 装饰性图标：`aria-hidden="true"`
- 仅图标的按钮：必须加 `aria-label="操作名称"`

---

## 11. 无障碍规范

| 场景 | 要求 |
|---|---|
| 模态框 / 抽屉 | `role="dialog" aria-modal="true" :aria-labelledby="titleId"` |
| 仅图标按钮 | `aria-label` |
| 装饰图标 | `aria-hidden="true"` |
| 侧边栏导航 | `<nav aria-label="主导航">` |
| 折叠展开控件 | `:aria-expanded` + `:aria-controls` |
| 确认框 | 打开时 auto-focus 确认按钮；支持 `Escape` 关闭、`Enter` 确认 |
| 搜索框 | `<label>` 包裹，内含 `<span class="sr-only">` |

---

## 12. 层叠顺序（z-index）

以下 z-index 已在系统中使用，新增组件必须避免冲突：

| z-index | 元素 |
|---|---|
| 40 | 移动端侧边栏遮罩 |
| 50 | 移动端侧边栏面板 |
| 60 | 通用 Modal.vue（默认） |
| 110 | 应用中心详情抽屉 |
| 13000 | ConfirmModal |
| 100000 | Toast 容器 |

---

## 附录：常见反模式（禁止事项）

| 禁止 | 原因 |
|---|---|
| 在同一层级混用「下划线 Tab」和「Chip Tab」 | 破坏视觉层级 |
| 自行编写 `z-index` 不查表格 | 容易和已有层级冲突 |
| 不加 `dark:` 对应色 | 暗色模式显示异常 |
| 在移动端用表格展示主要数据 | 表格需要横向滚动，体验差 |
| 卡片用 `<div>` 而非 `<button>` | 无法通过键盘导航 |
| 引入外部图标库 | 破坏 SVG 一致性，增加包体积 |
| 在 `<button>` 内部嵌套 `<a>` | 无效 HTML |
| 直接操作 DOM 切换主题 | 应通过 `useAppTheme()` |
| 直接用 `fetch` 发请求 | 应通过 `src/utils/axios.ts` |
