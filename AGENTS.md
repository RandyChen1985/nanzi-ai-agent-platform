## 交流语言

- **始终使用中文交流**，包括中间过程中的推理与思考，以及所有回复、汇报与文档说明。所有说明请优先用中文。与用户沟通、解释、总结时一律使用中文。

## 体验与动效（全局约束）

做界面 / 文案 / 交互 / 动效时必须遵守 Cursor 规则（`alwaysApply`）：

- [`.cursor/rules/experience-principles.mdc`](./.cursor/rules/experience-principles.mdc) — 八条：复杂留给系统，别留给用户
- [`.cursor/rules/motion-principles.mdc`](./.cursor/rules/motion-principles.mdc) — 七条：按状态变化设计，克制、同语言、可打断

## 项目技术栈与关键边界

- **运行时**：Python 3.11；Docker 基础镜像为 `python:3.11-slim`。禁止使用仅 Python 3.12+ 支持的语法。
- **后端**：FastAPI + Uvicorn + SQLAlchemy 2.x 异步 ORM + Pydantic 2。
- **前端**：Vue 3 + TypeScript + Vite 7 + Tailwind CSS 3，按现有 Vue 工程实现，不引入 React 方向的方案。
- **AI 编排**：AgentScope 2.x 是主运行时；OpenClaw、RAGFlow、MCP 是独立集成边界。修改路由或执行链前，先追踪 router、dispatcher、runner、tool 和权限预检。
- **数据库**：平台主库默认 MySQL，也支持 PostgreSQL。MySQL 使用 `db-prod/`，PostgreSQL 使用 `db-prod-pg/`，两套迁移不可混用；平台主库与外部数据源支持必须分开处理。
- **Redis**：Redis Stack/RediSearch 是平台运行依赖。
- **权限**：`menu:*` 控制菜单显示，`element:*` 控制具体功能。平台技能管理和待审核使用 `element:skills:admin`。
- **测试**：用例集中在 `tests/`（约 1.6 万条量级）。后端用 pytest；纯前端契约必须 `pytest --confcutdir=tests/frontend`（避免加载根 `conftest` 起库）；前端类型检查用 `vue-tsc --noEmit`。功能交付须补自动化测试、更新 `tests/CHECKLIST.md`，并遵守 `.cursor/rules/testing-conventions.mdc`（连真实开发库禁止无 WHERE 清表；无 DB 依赖打 `no_infrastructure`）。
- **数据库变更**：只新增对应版本的迁移 SQL，不直接修改本地或线上数据库。
- **执行边界**：本地开发需要重建前端 / 重启服务 / 实机验收时，Agent **可以且应当**执行 `./dev.sh`（含「代码已合」同步后）。仍禁止：生产库直接改数、未授权的生产部署脚本、以及与本机开发无关的远程破坏性操作。

## 测试执行范围（默认不跑全量）

**默认只跑与本轮改动相关的范围；全量只在用户明确要求时执行。**

全量代价很高（后端全量约 3~4 分钟、前端契约全量约 3~4 分钟，且会输出上千行日志把上下文吃掉），
而绝大多数改动只影响少数模块。每次改完就全量跑属于浪费，也会让真正该看的那几条失败被噪音淹没。

### 怎么确定「相关范围」

按**改了什么文件**往下找受影响的测试，而不是按目录直觉猜：

| 改动位置 | 该跑的范围 |
| --- | --- |
| `app/api/v1/endpoints/<x>.py` | `tests/api/v1/test_<x>*.py`，外加直接调用它的 service 测试 |
| `app/services/<x>.py` | `tests/services/test_<x>*.py`、`tests/api/**` 中引用该 service 的用例 |
| `app/utils/<x>.py` | 被谁 import 就跟着跑谁（可用 grep 反查 import 方） |
| `app/services/ai/**` | `tests/ai/**` 中对应子目录 |
| `frontend/src/**` | `tests/frontend/` 里 `-k <模块名>` 命中的契约，加上**直接引用该模块**的其它契约 |

其它要点：

- 改了**公共/基础模块**（如 `fs_access`、`workspaceActionEntries`、`utils/axios`）要适当放大范围，
  因为引用面广；这类改动在汇报里说明「因改动公共模块，放大了到 X 范围」。
- `tests/frontend/workspace_action_entries.mjs` 这类由 node 直跑的菜单行为测试，改了菜单项就手动跑一次。
- 类型检查按需跑，且**必须**用下面这条命令（见下条注意事项），它本身就是轻量门禁。

### 注意：不要用 `pnpm exec vue-tsc`

```bash
cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b
```

`pnpm exec vue-tsc` 会触发依赖重装，曾把 `node_modules` 装成混合状态（同一包出现 npm 实体目录 +
pnpm store 两份），直接导致打包产物里出现重复模块与跨 chunk 循环引用、首屏白屏。也不要因为
`| tail` 而误读退出码——`cmd | tail` 的 `$?` 是 `tail` 的，要单独取命令本身的退出码。

### 汇报时写清楚范围

收尾时说明「跑了哪些、为什么是这些」，以及**没跑什么**（例：`tests/api/v1` 定向 43 passed；
未跑后端全量/前端全量）。不要用「测试全部通过」这种让人误以为是全量的说法。

## 原型（prototypes/）

用户说「先给我看看效果」「出个 mock」「做个原型」时，按这套流程走：

1. **位置**：所有原型 HTML **只能**放 `prototypes/`。禁止放 `html/`、`docs/`、`frontend/public/` 或仓库根目录。
2. **命名**：`YYYY-MM-DD-<topic>.html`，日期是首次创建日，topic 用小写英文连字符（如 `2026-11-02-knowledge-doc-workspace.html`）。一个需求一个文件，多方案做在同一个文件里（tab / 并排），不拆成多个。
3. **登记**：写完或改名后**必须**跑 `python prototypes/build_index.py`，它会重写总览页 `prototypes/index.html`（该页是生成物，不要手工改）。
4. **自包含**：CSS/JS 内联，不引外部资源，双击即可打开；`<title>` 写成「功能 · 做了什么」。
5. **顺序**：先出原型让用户确认，确认后再改实现代码——不要跳过原型直接写实现。
6. 完整规范见 [`prototypes/prototypes.md`](./prototypes/prototypes.md)。

## Git 协作：用户说「代码已合」

用户表示 PR/代码已合并后，**必须立即执行本地 git 同步**，不要只口头确认：

1. `git fetch origin`
2. **切回开发分支**：`git checkout dev-agentscope-mcp2.x`
   —— 这是当前唯一的开发分支，日常开发都在它上面。`dev-agentscope` **已废弃**，不要再切过去。
3. 把刚合并的结果快进回来：`git merge --ff-only origin/main`
   —— PR 固定从 `dev-agentscope-mcp2.x` 提到 `main`，合并结果落在 `origin/main` 上。
4. 汇报：主工作分支最新 commit、与远程是否一致
5. 同步完成后执行 `./dev.sh`（重建/重启本地开发环境），并汇报结果

**不要做的事**：不 `rebase`、不对共享分支 `push --force`（PR 合并已产生 merge commit，改写历史会让远程记录与 PR 对不上）。合并后一律用 `--ff-only` 快进；出现冲突先汇报再问，不要自行 resolve。

**不要**在用户未要求时擅自创建 PR 或 force push。

## Git 协作：创建 / 更新 Pull Request

用户要求创建或更新 PR 时，**必须**按仓库根目录 [`PULL_REQUEST_TEMPLATE.md`](./PULL_REQUEST_TEMPLATE.md) 填写标题与正文（概要、核心变更、表结构变更清单、Commit Log、测试覆盖、备注），不要使用默认的 Summary/Test plan 两段式。提交前同步更新 `tests/CHECKLIST.md`，并在 PR 中注明。

**分支约定**：开发在 `dev-agentscope-mcp2.x`，PR 一律提向 `main`（`--base main --head dev-agentscope-mcp2.x`）。`dev-agentscope` 已废弃，不再作为 head 或 base。

## 开发环境服务启停

本地开发环境的编译、启停与重启：**允许并鼓励** Agent 在需要时主动执行 `./dev.sh`（功能改完要验 UI、合码同步后要刷新运行态等）。执行前用一两句说明目的；执行后汇报成功/失败要点，能接着做浏览器/接口验收的就接着做，不要把「请你跑 ./dev.sh」甩回用户。

仍禁止：直接改生产数据库、未明确授权的生产/预发部署流水线、以及仓库外的破坏性运维命令。
