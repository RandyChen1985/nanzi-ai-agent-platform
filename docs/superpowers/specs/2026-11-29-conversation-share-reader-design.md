# 会话分享页阅读器化（方案 B）：可折叠目录、轮次卡与内容层修复

日期：2026-11-29
原型：[`prototypes/2026-11-29-conversation-share-reader.html`](../../../prototypes/2026-11-29-conversation-share-reader.html)

## 背景

`/share/:shareId` 公开分享页（`frontend/src/views/SharedConversation.vue`）目前是「标题 + 一行灰字元信息 + 气泡流 + 固定页脚」的极简版。实测有三类问题：

1. **访客不知道该信谁**：没有平台品牌、正文页没有「由谁分享」（`meta.owner_display` 只在密码卡片出现过），与文件分享页 `/s/:shareId` 的头部口径不一致；有效期埋在 10.5px 灰字里，快到期时无提示。
2. **长会话没法读**：上限 500 轮 / 2MB，20 轮以上就只能从头滚；消息没有轮次号与锚点，没法说「你看第 3 轮」；没有回顶与阅读进度；`v-for` 全量渲染会把所有 echarts / mermaid 一起挂载。
3. **内容层两个真 bug**：图片链接清洗残留 `!`；`/static/uploads` 在只读分支被跳过重映射，图会 404。

用户确认走**方案 B**，并要求目录可折叠。

## 已确认的产品决策

| 决策点 | 结论 |
|---|---|
| 布局 | 左侧目录（概览事实卡 + 问题导航）+ 右侧 720px 阅读宽度；桌面双列，窄屏单列 |
| 折叠形态 | `expand`（236px）/ `rail`（56px 图标条）/ `hidden`（完全收起，目录变顶栏浮层）/ `float`（悬浮目录） |
| 折叠图标 | 收起用「面板折叠」图标（矩形 + 分割线 + 左箭头），展开用 `≡`，浮层用 `✕` 关闭 |
| 偏好记忆 | `localStorage['share:toc-mode']`，读失败（隐私模式）降级为本次会话内存有效 |
| 默认形态 | 首次访问：`≥820px` 悬浮目录（正文全宽），`<820px` 完全收起走顶栏浮层；用户手动选过则一律以偏好为准 |
| 品牌 | 复用 `useBranding()`（公开接口 `/api/portal/auth/branding`），不硬编码产品名与 logo |
| 主题 | **本期仍固定浅色**（公开链接不跟随系统主题，避免深色下 Markdown 对比度失控）；深色与字号调节留到后续 |
| 打印 | 新增 `@media print`：去底色/浮层/固定定位，表格自适应，卡片避免跨页断开 |
| 访客带走内容 | 单答「复制回答（Markdown）」、单问「复制提问」、顶栏与页脚「复制链接」 |
| 不做 | 用户提问里的附件占位（历史表没有附件字段，需先做表结构变更，单独立项） |

## 组件结构

单文件 `frontend/src/views/SharedConversation.vue`，四态保持原样（`loading` / `locked` / `ready` / `error`），分三块：

```
loading    骨架屏（结构对齐真实布局：品牌条 + 标题 + 卡片）
locked     品牌条 + 密码卡（显示密码 / 错误后剩余次数 / 联系分享人 / 12 小时免重复）
error      品牌条 + 统一措辞 + 三条可能原因 + 「联系分享人要一份新的 / 返回平台首页」
ready      grid(aside, main)
             aside 概览事实卡（分享人/智能体/轮次/对话时间/有效期）
                   问题导航 header（标题 + 折叠按钮）
                   turn 列表（rail 形态只剩序号 + hover 摘要）
                   底部 ≡ 展开（仅 rail）
             main  sticky header（品牌 + 只读分享 + 由 X 分享 + [hidden 时 ☰ 目录] + 复制链接）
                   h1 + chips（轮次 / 对话时间 / 有效期，≤48h 变琥珀色）
                   article × N（轮次头 序号+时间+复制按钮；问题；回答；工具条）
             sticky footer（只读快照 · 冻结时刻 + 打印 / 复制链接）
             hidden 时的浮层目录（顶栏 ☰ 打开，✕ 关闭，内含「展开为侧栏」）
```

### 状态与派生

- `tocMode: 'expand' | 'rail' | 'hidden' | 'float'`，`localStorage` 持久化，读失败静默降级。
- `turns`：把 `content.messages` 折叠成「一问一答」，assistant 消息并入同轮的回答；快照以 assistant 开头时单独成轮（问题为空）。
- `activeTurn`：`IntersectionObserver`（`rootMargin: '-20% 0px -60% 0px'`）标出目录当前项。
- 滚动进度条与回顶按钮监听 `window` 滚动（真实页面滚动的是 document，不是内部容器）。

## 内容层修复

### 1. 图片链接残留 `!`（后端）

`GENERATED_LINK_RE` 只匹配 `[文字](url)`，遇到 `![图](url)` 会把 `!` 留在原地，渲染成「!📎 图（文件未随分享提供）」。

改法：在 `sanitize_assistant_content` 里先跑一条图片专用正则 `GENERATED_IMAGE_RE`（带前导 `!`，alt 可为空），再跑原有链接正则。alt 为空时用「附件」兜底。

### 2. 只读分支跳过 `/static/uploads` 重映射（前端）

`MessageRenderer.vue` 的 `readonly` 分支在路径重映射之前直接 `return`。`/static/uploads` 是 `app/main.py` 里无鉴权挂载的静态目录，公开分享页可以放行。

改法：把「相对 `uploads/…` 与绝对路径 → `/static/uploads/<basename>`」这一段在 `readonly` 时也执行，其余（`fs/preview`、产物下载按钮、citation 角标、本地路径「打开」链接）继续跳过。

### 3. 时间戳对比度与语义

时间戳从 `10px / #9ca3af`（白底约 2.8:1）提到 `11.5px / #6b7280`；每轮用 `<article aria-label="第 N 轮问答">`，目录用 `<nav aria-label="问题导航">`。

## 测试计划

后端（pytest，纯函数，无基础设施）：

- 图片 markdown 被降级成「📎 名称（文件未随分享提供）」且不残留 `!`；
- alt 为空的图片链接降级为「📎 附件（…）」；
- 原有链接/裸 URL/快捷按钮用例不回归。

前端契约（`pytest --confcutdir=tests/frontend`）：

- `tests/frontend/share_reader_toc.mjs`：node 真跑 `utils/shareReaderToc.ts` 的默认形态推导（三档断点）、非法偏好回落、存储失败降级；
- `test_shared_conversation_page_contract.py` 扩充：折叠三档、`localStorage` 键、品牌复用 `useBranding`、轮次卡 `aria-label`、打印样式、复制入口存在。

静态检查：`npm --prefix frontend run typecheck`（`vue-tsc -b`，根目录 `vue-tsc --noEmit` 是假绿）。

## 风险

- **回归面**：分享页是公开页，改动后必须手工过一遍四态 + 折叠三档 + 移动端宽度（<820 / 820–1080 / >1080）。本仓库不代跑 `./dev.sh`，实机验收由用户执行。
- **`localStorage` 在第三方 iframe**：访问态仍只走 `sessionStorage`（token），`localStorage` 只存 UI 偏好，被拦时静默降级，不影响看内容。
- **打印**：canvas 渲染的图表打印会丢，属于 echarts 自身限制，本期不做导出服务端图片。
