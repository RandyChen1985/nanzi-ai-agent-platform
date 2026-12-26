# 知识库连接失败空态 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** RAGFlow 连接中或连接失败时，整个知识库工作台不再渲染，只显示一个可重试、可诊断的连接空态；连接确认成功后才显示原工作台。

**Architecture:** 新增 `KnowledgeConnectionState.vue`，集中承载连接中 / 断连两态、重新连接、配置指引抽屉和诊断信息。`KnowledgeBaseManagement.vue` 依据 `engineStatus === 'connected'` 控制页头操作、流程指引、移动工具条和整块工作台；`stale` 缓存响应也归入 `disconnected`，重试强制绕过列表缓存。

**Tech Stack:** Vue 3 + TypeScript + Tailwind CSS 3；前端契约测试使用 pytest 源码断言。

---

### Task 1: 锁定连接状态的契约测试

**Files:**
- Create: `tests/frontend/test_knowledge_connection_empty_state_contract.py`
- Modify: `tests/frontend/test_knowledge_list_refresh_contract.py`

- [x] **Step 1: Write the failing test**

覆盖：非 `connected` 状态渲染 `KnowledgeConnectionState` 且原工作台 / 移动工具条 / 流程指引被门禁；旧黄色故障条和缓存警告不再出现；空态含重新连接、配置指引、可展开诊断、复制诊断；`stale=true` 进入 `disconnected`；重新连接调用 `fetchDatasets(true)` 绕过 60 秒缓存。

- [x] **Step 2: Run tests to verify failure**

```bash
pytest --confcutdir=tests/frontend tests/frontend/test_knowledge_connection_empty_state_contract.py tests/frontend/test_knowledge_list_refresh_contract.py -q
```

Expected: 新契约失败（缺少组件 / 门禁），旧 stale 契约与新语义冲突。

### Task 2: 建立连接空态组件

**Files:**
- Create: `frontend/src/components/knowledge/KnowledgeConnectionState.vue`

- [x] **Step 1: Implement the component**
  - 接收 `status: 'checking' | 'disconnected'`、`errorMessage`、`ragflowApiUrl`、`apiKeyConfigured`；
  - 发出 `retry`；
  - 断连态显示“知识库暂时无法使用”、主操作「重新连接」、次操作「查看配置指引」、`<details>` 连接诊断；
  - 连接中态显示加载插画与“正在连接知识库引擎…”，不显示按钮；
  - 配置指引抽屉含 3 步说明、当前连接摘要、复制诊断信息；支持关闭、Esc、焦点进入与归还、Tab 循环；
  - 动画尊重 `prefers-reduced-motion`。

- [x] **Step 2: Re-run component contract assertions**

```bash
pytest --confcutdir=tests/frontend tests/frontend/test_knowledge_connection_empty_state_contract.py -q
```

Expected: 组件相关断言通过，主页面门禁相关断言仍失败。

### Task 3: 接入知识库管理页

**Files:**
- Modify: `frontend/src/views/KnowledgeBaseManagement.vue`

- [x] **Step 1: Gate the workbench**
  - 新增 `isEngineConnected`；
  - 头部业务操作 / 帮助入口只在 connected 显示；
  - 非 connected 时渲染 `KnowledgeConnectionState`，隐藏流程指引、移动工具条、错误横幅与整块工作台；
  - 手机非 connected 时保留「知识库管理 + 连接状态」标题条。

- [x] **Step 2: Fix failure state transitions**
  - 删除旧黄色故障条、`showErrorBanner`、`friendlyRagFlowError` 与旧缓存提示；
  - `response.data.stale === true` 写入通用失败原因并把 `engineStatus` 置为 `disconnected`；
  - 重试调用 `fetchDatasets(true)`，绕过 60 秒缓存；
  - 失败时不清空内存选择，重连成功后恢复原视图。

- [x] **Step 3: Run the new / updated contracts**

```bash
pytest --confcutdir=tests/frontend tests/frontend/test_knowledge_connection_empty_state_contract.py tests/frontend/test_knowledge_list_refresh_contract.py -q
```

Expected: PASS。

### Task 4: 定向回归与收尾

**Files:**
- Modify: `tests/CHECKLIST.md`

- [x] **Step 1: Run directly affected contracts**

```bash
pytest --confcutdir=tests/frontend -k "knowledge_connection_empty_state or knowledge_list_refresh or knowledge_disabled_state or knowledge_header_mobile or knowledge_mobile_compact or knowledge_mobile_layout or knowledge_flow_guide or hero_silhouette" tests/frontend -q
```

- [x] **Step 2: Run SFC compile and type check**

```bash
node tests/frontend/compile_vue_templates.cjs
cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b
```

- [x] **Step 3: Review diff and update the checklist status**
  - 把原型条目的状态改为已实现 / 待验收，并新增实现说明；
  - 不提交 git，不运行 `./dev.sh`。

**未做范围：** 不改后端接口；不改 3 个状态之外的业务操作；不跑全量测试。
