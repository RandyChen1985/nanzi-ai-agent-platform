# 工作台下一批组件落地计划

> 原型：`prototypes/2026-12-27-workbench-next-widgets.html`

**Goal:** 按已确认的原型，为自定义工作台落地「访问申请与审批」「团队空间最近更新」「我的收藏」三款组件。

**Architecture:** 不新增数据库表。审批和收藏复用现有门户接口；团队最近更新新增一个只读聚合接口，复用现有团队空间 ACL 与文件权限判定。三款组件沿用工作台的目录、类型白名单、画布分发和配置抽屉机制。

**Tech Stack:** FastAPI / Pydantic 2 / Vue 3 / TypeScript / Tailwind CSS / pytest / node contract tests。

## 范围

- 新 type：`access_requests`（8 栏）、`team_recent`（8 栏）、`favorites`（4 栏）。
- `access_requests`：真实管理员权限决定是否显示「待我审批」；非管理员只显示「我提交的」；支持通过、驳回（必填原因）、撤回。
- `team_recent`：按 `limit`、`days` 配置加载团队空间最近更新的文件；支持按空间筛选、搜索、空态、截断提示，点击后在当前页弹框预览/下载。
- `favorites`：汇总报表收藏和知识库收藏，可取消收藏、打开对应页面；「加入快捷入口」把收藏合并进当前视图已有 `quick_links`（没有则新建一张）。
- 不做：新增权限体系、数据库迁移、工作台预设默认视图调整。

## 任务

### Task 1：后端白名单与配置清洗

- 测试：在 `tests/api/portal/test_workbench_layout_api.py` 增加三款组件可被白名单接受、`limit`/`days` 范围被钳制的断言。
- 实现：`app/services/workbench_layout_service.py` 添加类型、默认 span、`_sanitize_widget_config` 分支。
- 验证：定向后端用例。

### Task 2：团队空间最近更新接口

- 测试：新增 `tests/services/test_workbench_team_recent_service.py`，覆盖按 mtime 过滤与排序、隐藏目录、权限过滤、截断和计数；再测接口返回结构。
- 实现：新建 `app/services/workbench_team_recent_service.py` 做无数据库文件扫描；在 `app/api/v1/endpoints/fs_team.py` 新增
  `GET /api/v1/chat/fs/team-spaces/recent`，经现有 ACL 取可见空间后聚合返回 `spaces` 与 `items`。
- 扫描护栏：不跟随软链、跳隐藏目录与常见依赖目录、限制深度和节点数并返回 `truncated`。
- 验证：定向 service 测试。

### Task 3：前端类型、目录与画布分发

- 测试：新增 `tests/frontend/test_workbench_next_widgets_contract.py`，锁住类型、目录、画布分支、接口和权限边界。
- 实现：类型联合、目录条目、默认配置、组件库图标、新建视图微缩预览、画布分发和配置抽屉。
- 验证：定向前端契约。

### Task 4：三个组件实现

- `WorkbenchAccessRequestsWidget.vue`：加载 mine / pending，管理员才能回调 pending；通过/驳回/撤回弹窗，错误与空态。
- `WorkbenchTeamRecentWidget.vue`：加载团队最近接口，空间 chips、搜索、分组、站内预览弹框。
- `WorkbenchFavoritesWidget.vue`：加载两个收藏数据源，类型 Tab、取消收藏、打开与导入快捷入口事件。
- `PersonalWorkbench.vue` 接入 favorites 的导入事件：在布局层面合并链接，沿用 undoable update / persist。
- 验证：契约与纯函数行为测试。

### Task 5：验证与记录

- 跑定向后端测试（`--noconftest`，`no_infrastructure`）与前端契约；执行
  `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`。
- 更新 `tests/CHECKLIST.md`，写清改动文件、验证范围和未运行项。
- 不执行 `./dev.sh`，不提交 commit。

## 后续修订：HTML 多文件目录预览与双入口

**背景：** 弹窗里的 HTML 是 `srcdoc` 单文件渲染；`index.html` 引用同目录 CSS / JS
时，相对路径没有目录 base URL，且 iframe 不能带 API 鉴权头，所以资源 404，
页面无法正常渲染。需要复用画布已有的目录签名票据。

**Goal:** HTML 预览改为目录级签名 iframe；同时每个文件保留「预览」和
「在工作空间打开」两个入口。

### Task 6：`serve-ticket` 前端请求支持 ref-only

- 测试：`tests/frontend/test_workbench_next_widgets_contract.py` 断言
  `requestWorkspaceServeTicket` 允许 `path?: string` / `ref`；`!path && !ref`
  返回 null。
- 实现：`frontend/src/utils/workspaceFilePreview.ts` 的选项 `path` 改为可选，读取
  `ref = String(options.ref || '').trim()`；POST body 仅在 path / ref 有值时携带，
  保留 path 调用方原行为；失败仍静默返回 null 让单文件预览回退。
- 验证：前端契约与现有 `test_multifile_html_canvas_contract.py`。

### Task 7：弹窗支持目录签名 URL

- 测试：契约断言 `LogFilePreviewPayload` 有 `serveUrl` / `serveExpiresAt`，
  `LogFilePreviewModal` 用 `htmlServeUrl` 选择 `:src` iframe，同时保留
  `:srcdoc="textContent"` 回退；serve iframe 无 `allow-same-origin`，允许
  `allow-scripts allow-forms allow-modals allow-popups`。
- 实现：`LogFilePreviewModal.vue` 增加两个可选字段与 `htmlServeUrl` 计算属性；
  HTML 分支有 serveUrl 走 iframe `:src`，否则仍走 srcdoc。
- 验证：Vue 模板编译、vue-tsc、前向契约。

### Task 8：团队最近更新接入票据，并恢复跳转打开

- 测试：`tests/frontend/workbench_team_links.mjs` 覆盖 HTML 有票据时带上
  serveUrl / serveExpiresAt、非 HTML 不带；恢复 `teamFileParentRef`、
  `buildWorkbenchTeamFileUrl`、`findWorkbenchTeamFile` 的行为断言。契约断言
  组件调用 `requestWorkspaceServeTicket`、有 `computeServeRenewalDelay` 续签，
  模板同时保留 `openItem` 与 `openInWorkspace`。
- 实现：
  - `workbenchTeamLinks.ts`：`buildTeamRecentFilePreviewPayload(file, ticket?)`
    在 HTML + ticket 时附加两个 serve 字段；恢复父目录 + `open_file` 的跳转 URL
    工具与目录条目查找函数。
  - `WorkbenchTeamRecentWidget.vue`：点击文件时对 HTML 调用
    `requestWorkspaceServeTicket({ ref: item.ref, name: item.name })`；只在
    `payload.type === 'html'` 换票，失败则原 srcdoc 回退；用 `watch(filePreview)`
    + `computeServeRenewalDelay` 在过期前用 ref 续签并替换 `filePreview`，关闭预览
    或卸载时清定时器。增加 `previewOpeningRef` 防止慢请求覆盖后点文件。
  - 行内拆出独立「预览」和「打开」按钮；打开调用
    `buildWorkbenchTeamFileUrl(item.ref)` 后 `emit('navigate', url, false)`。
  - 恢复 `frontend/src/views/WorkspaceManage.vue` 上一版 `open_file` 一次性参数
    （`consumeInitialOpenFile` + `findWorkbenchTeamFile`），跳转可以真正定位文件
    并调用既有 `handlePreview`；打开后清掉 `open_file`。
- 验证：Node 纯函数行为测试、工作台前端契约、`vue-tsc -b`、模板编译。

### Task 9：清单与验证

- 更新 `tests/CHECKLIST.md`，注明预览/下载与跳转打开双入口、HTML 目录票据、
  回退策略及定向测试结果。
- 不执行 `./dev.sh`；只在用户当次要求时提交。

## 后续修订：团队最近更新后端防护（2026-12-28 复审）

- API 增加按用户固定窗口限流与 `refresh` 冷却/独立配额，超限返回 429；全局扫描
  使用每事件循环信号量与等待超时，过载返回 503，避免无界线程池队列堆积。
- 同参数扫描使用 single-flight 合并（含 `refresh` 维度），短 TTL 内存缓存增加
  单用户 24 条上限，避免参数组合刷爆缓存 key。
- 扫描预算：所有被分佣预算暂停的空间（不再只限选中空间）都保留暂停目录与已扫
  条目集合，首轮结束后用剩余全局预算按顺序回补；选中空间仍优先。
- 测试：非选中空间预算回补、429/refresh 冷却、single-flight、信号量过载 503、
  单用户缓存上限。
