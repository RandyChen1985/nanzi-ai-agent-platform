# Workbench Personal Cards Redis Implementation Plan

**Goal:** 把「今日关键待办」「专注与里程碑」改成账号级 Redis 数据，刷新/换设备继续。

**Architecture:** 新增账号级 Redis Hash（todos / milestones）与 JSON（focus）+ 两个
Portal 接口；前端新 composable 统一读取和发动作，两个卡片通过 prop 拿到数据，
不再写 `widget.config`。不改数据库表。

**Tech Stack:** FastAPI, redis.asyncio, Pydantic 2, Vue 3 + TypeScript。

---

### Task 1: 后端账号级状态服务

**Files:**
- Create: `app/services/workbench_personal_state_service.py`
- Test: `tests/api/portal/test_workbench_personal_state_service.py`

- [ ] 写失败测试：无数据返回空 todos/milestones + idle 25 分钟 focus；
  `add_todo` 写入 Redis Hash 并返回新状态，账号 id 隔离；
  `toggle_todo`/`delete_todo` 幂等；上限 50/10 和非法日期/文本报 ValidationError。
  命令：`.venv/bin/python -m pytest tests/api/portal/test_workbench_personal_state_service.py -q`
- [ ] 实现 `get_personal_state(redis, user_id, now_ms=None)`、`apply_personal_action(redis, user_id, action, now_ms=None)`；
  keys 为 `agent:workbench:personal:todos|milestones:{user_id}` 和
  `agent:workbench:personal:focus:{user_id}`；Hash 字段为 item id，value 为 JSON。
- [ ] 写失败测试：focus 的 start/pause/reset/set_duration、到点 finished、
  `server_now_ms`、WATCH 冲突重试；实现 Redis `WATCH/MULTI` CAS 循环。
- [ ] 重跑后端定向测试。

### Task 2: Portal 接口

**Files:**
- Modify: `app/api/portal/endpoints/workbench.py`
- Test: `tests/api/portal/test_workbench_personal_state_api.py`

- [ ] 写失败测试：GET 返回 `{todos,milestones,focus,server_now_ms}`；
  POST `/personal-state/actions` 支持 add_todo/toggle_todo/delete_todo、
  add_milestone/delete_milestone、focus_start/focus_pause/focus_reset/focus_set_duration；
  Redis 不可用返回 503。
- [ ] 实现 Pydantic action 模型和两个 endpoint，用户 id 取自 `require_api_key`。
- [ ] 重跑 targeted tests。

### Task 3: 前端 composable

**Files:**
- Create: `frontend/src/composables/useWorkbenchPersonalState.ts`
- Modify: `frontend/src/types/workbench.ts`
- Test: `tests/frontend/test_workbench_personal_state_contract.py`

- [ ] 写失败契约断言：类型、GET `/personal-state`、POST `/personal-state/actions`、
  动作队列、错误状态、focus 的 `ends_at/server_now_ms`。
- [ ] 实现 reactive 状态：todos/milestones/focus/loading/error/pending；
  `load()`，`addTodo/toggleTodo/deleteTodo/addMilestone/deleteMilestone/startFocus/
  pauseFocus/resetFocus/setFocusDuration`，动作串行并在成功后用服务端状态覆盖；
  监听 `visibilitychange` 重新 load。
- [ ] 跑契约测试 + `vue-tsc -b`。

### Task 4: 接入两个卡片

**Files:**
- Modify: `frontend/src/views/PersonalWorkbench.vue`
- Modify: `frontend/src/components/workbench/WorkbenchCanvas.vue`
- Modify: `frontend/src/components/workbench/WorkbenchNotesWidget.vue`
- Modify: `frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue`
- Modify: `frontend/src/constants/workbenchCatalog.ts`
- Test: `tests/frontend/test_personal_workbench_contract.py`

- [ ] 写失败断言：notes/focus 不再使用 widget.config items/milestones，
  不再 emit update-widget；Notes 增删勾选调个人状态动作；focus 用 ends_at 倒计时、
  按钮调 start/pause/reset；模板不再生成演示待办/里程碑。
- [ ] 修改 PersonalWorkbench：use personal composable，挂载时 load，
  把 personal state 传给 Canvas；Canvas 透传给两张卡。
- [ ] 修改两张卡：从 props 读数据、调 personal 动作；保留现有高度 class；
  loading/error/retry 显示。
- [ ] 配置抽屉的 focus_minutes 路径接账号级 `setFocusDuration`。
- [ ] 跑 `tests/frontend -k workbench`、模板编译、`vue-tsc -b`。

### Task 5: 清理与回归

- [ ] 搜索 `config.focus_minutes` / `config.items` / `config.milestones` 在这两张卡的残留；
- [ ] 跑后端布局 + 个人状态测试、前端工作台契约、模板编译、`vue-tsc -b`；
- [ ] 更新 `tests/CHECKLIST.md`（不提交）。
