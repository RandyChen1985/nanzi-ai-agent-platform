# 工作台个人卡片按 widget id 隔离 Implementation Plan

> **For agentic workers:** Required sub-skill: use `superpowers:executing-plans` inline, or dispatch one worker per task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把「今日关键待办」「专注与里程碑」的 Redis 状态从账号级共享改为 user_id + widget_id 隔离。

**Architecture:** 继续使用 Redis 的三类状态（todos Hash、milestones Hash、focus String），所有 key 增加 widget_id 后缀；GET/POST 均带 widget_id。前端每个卡片实例使用自己的 widget.id 调用 composable，不再由页面统一持有 personal state；旧 widget.config 先按一次性、仅空 key、幂等策略迁移到 per-widget 状态，再在布局白名单归一化时丢弃字段。

**Tech Stack:** FastAPI、Pydantic 2、redis.asyncio、Vue 3 + TypeScript。

---

### Task 1: 后端存储键与 API 按 widget 隔离

**Files:**
- Modify: `app/services/workbench_personal_state_service.py`
- Modify: `app/api/portal/endpoints/workbench.py`
- Test: `tests/api/portal/test_workbench_personal_state_service.py`
- Test: `tests/api/portal/test_workbench_personal_state_api.py`

- [ ] 写失败的隔离测试：同 user 不同 widget id、同 widget id 不同 user 互不影响；账号级旧 key 不读取。
- [ ] `_todos_key` / `_milestones_key` / `_focus_key` 增加 widget_id；`get_personal_state`、动作执行和 `apply_personal_action` 接收/读取 widget_id；`WorkbenchPersonalStateAction` 增加必填 widget_id，空白/超长返回校验错误。
- [ ] GET `/personal-state` 增加必填 `widget_id` query；POST `/personal-state/actions` 传 `widget_id`。
- [ ] 跑上述两个定向测试文件通过。

### Task 2: 清掉旧 card config 数据

**Files:**
- Modify: `app/services/workbench_layout_service.py`
- Test: `tests/api/portal/test_workbench_layout_api.py`

- [ ] 更新测试预期：notes / focus_countdown 的 `config` 归一化为 `{}`，旧 `items` / `milestones` / `focus_minutes` 被丢弃。
- [ ] 改 `_sanitize_widget_config` 这两个分支返回 `{}`；其它类型不变。
- [ ] 跑 `tests/api/portal/test_workbench_layout_api.py`。

### Task 3: 前端卡片级状态与调用

**Files:**
- Modify: `frontend/src/composables/useWorkbenchPersonalState.ts`
- Modify: `frontend/src/components/workbench/WorkbenchNotesWidget.vue`
- Modify: `frontend/src/components/workbench/WorkbenchFocusCountdownWidget.vue`
- Modify: `frontend/src/components/workbench/WorkbenchCanvas.vue`
- Modify: `frontend/src/views/PersonalWorkbench.vue`
- Test: `tests/frontend/test_workbench_personal_state_contract.py`
- Test: `tests/frontend/test_personal_workbench_contract.py`

- [ ] 更新契约测试：组件用 `props.widget.id` 调 composable；Canvas 不再接收 personal；GET 带 `widget_id` 查询、POST body 带 `widget_id`；同 id 复用状态；配置抽屉读当前 widget 的 state。
- [ ] composable 按 widgetId 缓存状态；`load` 的 GET 带 widget_id；`enqueueAction` 的 POST body 带 widget_id；保留 loaded/visibility/errorArea/actionEpoch/client add id。
- [ ] 两个卡片在 setup 中用 props.widget.id 调用 composable；组件卸载清理监听、挂载 load。Canvas/页面移除 personal 透传；页面用 getter 读写专注时长。
- [ ] 跑 `pytest --confcutdir=tests/frontend tests/frontend -k "workbench or session_cleanup"`、`vue-tsc -b`、`node tests/frontend/compile_vue_templates.cjs`。

### Task 4: 复核与回归

- [ ] `git diff --check`；相关后端定向测试（personal state、layout、template、team tools）通过。
- [ ] 不跑全量；不执行 `./dev.sh`，不操作数据库。

## 后续修订：独立复审后的后端加固（2026-12-28）

- [ ] 活跃 TTL：布局读取按用户节流刷新当前所有 personal widget；保存/重置在 DB
  事务提交后刷新当前卡片、给被移除卡片设 7 天 TTL；修复只按写入续期的静默过期。
- [ ] 布局保存/重置的 Redis 副作用改挂 SQLAlchemy `after_commit`，回滚不提前改 TTL。
- [ ] 新增 `agent:workbench:personal:layout-widgets:{user_id}` 缓存 id→type；个人状态
  接口命中缓存时不再读整份布局，缓存缺失时回源 DB 并回填。
- [ ] 旧 `widget.config` 中的待办/里程碑/专注时长在丢弃前一次性迁移到 per-widget
  key（仅空 key、独立迁移标记、新 key 非空不覆盖；Redis 不可用时不覆盖旧布局）。
- [ ] 补测试：迁移幂等、旧配置读取/保存、TTL 续期、提交后置动作、缓存命中不走 DB。

## 第二轮复审修订（2026-12-28）

- [ ] 布局状态使用单调版本 `(layout 行 id, revision)`；重置以旧行 id + revision+1
  作为墓碑版本，重置后新建行 id 更大，保证保存 TTL 与映射缓存始终以最新版本为准。
- [ ] TTL 与映射缓存写入走 `WATCH/MULTI` 原子版本门控，旧版本整批拒绝；缓存另带
  `agent:workbench:personal:layout-version:{user_id}` 高水位，快照版本不等于高水位时不命中。
- [ ] 个人状态归属校验回源 DB 后用布局版本条件回填；旧数据库快照晚到时会被拒绝并
  重读当前缓存，不能重新授权已移除的 widget。
- [ ] 旧设计文档已同步：旧 `widget.config` 由“不迁移”修订为一次性迁移（仅新 key
  为空、幂等、新 key 非空不覆盖），旧账号级共享 key 仍不迁移。
- [ ] 回归测试覆盖：旧缓存/旧 TTL 回调乱序不覆盖、旧 DB 快照回填不授权已移除卡片、
  重置后新建仍单调、迁移与缓存版本校验。
