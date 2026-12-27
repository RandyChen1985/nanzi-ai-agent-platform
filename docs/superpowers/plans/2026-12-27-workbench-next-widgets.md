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
