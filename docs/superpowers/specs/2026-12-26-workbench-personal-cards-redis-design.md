# 工作台「今日关键待办」「专注与里程碑」账号级数据设计

> 已被 [按用户 + widget id 隔离](./2026-12-27-workbench-personal-widget-state-design.md) 取代（2026-12-27）。本文保留作历史背景，当前实现口径以新设计为准。

## 背景

两张卡片目前把待办、里程碑存进 `portal_workbench_layouts.layout_json` 的
`widget.config`，专注计时状态只存在组件内存里。结果是：

- 模板会写入「阶段评审节点」「点击右上角…拖拽」等演示内容，看起来像假数据；
- 换视图/删除卡片会随布局配置一起看不到数据；番茄钟刷新就回到 25:00。

本次把两张卡的真实业务数据改成账号级 Redis 数据，脱离布局 JSON。

## 已确认的需求边界

- 按账号共享一份：同账号所有视图里的同类卡片读同一份数据。
- 「今日关键待办」是普通待办，**不按自然日重置**；只有勾选完成/删除才变化。
- 番茄钟刷新或换设备后继续倒计时。
- 旧布局里的 `items` / `milestones` / `focus_minutes` 最初不迁移，从前端不再读取；
  **2026-12-28 复审后修订**：为避免升级时静默丢失旧数据，后端改为在丢弃前做一次性迁移。
  仅在目标 per-widget key 为空时写入，每类数据有独立幂等标记，重复读取/保存不会重复迁入；
  新 key 已有数据时绝不覆盖；在迁移标记有效期内，用户清空新数据也不会被旧配置重新迁回。详见
  [2026-12-27 个人卡片按 widget 隔离设计](./2026-12-27-workbench-personal-widget-state-design.md)。
  旧账号级共享 Redis key 仍不迁移。

## 存储

不放进 `agent:portal_prefs:{user_id}`：那是多个页面整份回写的共享偏好文档，
容易互相覆盖。新增三个账号级 key，不设 TTL：

| key | 类型 | 说明 |
| --- | --- | --- |
| `agent:workbench:personal:todos:{user_id}` | Redis Hash | field=todo id，value=JSON `{text, done, created_at}` |
| `agent:workbench:personal:milestones:{user_id}` | Redis Hash | field=milestone id，value=JSON `{title, target_date, created_at}` |
| `agent:workbench:personal:focus:{user_id}` | String JSON | `{duration_minutes, remaining_seconds, ends_at, updated_at}` |

Hash 的字段级写入让多个标签页分别增删待办时不会互相覆盖整份列表。
列表按 `created_at` 排序（待办新→旧，里程碑旧→新），不依赖 Redis Hash 顺序。

番茄钟：

- `ends_at` 为 null 时不运行；`remaining_seconds` 保存暂停/归零后的剩余秒数。
- `ends_at` 为毫秒时间戳时不看 `remaining_seconds`，用 `ceil((ends_at - now)/1000)` 算剩余；
  到点后即“本轮完成”。服务端返回 `server_now_ms` 供前端校对时钟差。
- 开始：若已到点则重置为 `duration_minutes`，设 `ends_at = now + remaining * 1000`。
- 暂停：把当前剩余秒数写回 `remaining_seconds`，并清空 `ends_at`。
- 重置：`ends_at = null`，`remaining_seconds = duration_minutes * 60`。
- 修改专注时长：写 `duration_minutes`；非运行时同时重置剩余秒数。
- 专注状态修改在服务端串行化（Redis `WATCH/MULTI` 或等价 CAS 重试），不会丢操作。

服务端校验：待办最多 50 条/文本 ≤200 字；里程碑最多 10 个/标题 ≤48 字/日期 `YYYY-MM-DD`
且是有效日期；时长 5–90 分钟；文本非空。超限/非法返回 400，不静默截断。

## 接口

新增 Portal 路由（仍用 `require_api_key`，user_id 只取当前登录用户）：

- `GET /api/portal/workbench/personal-state`
  返回 `{todos, milestones, focus, server_now_ms}`；无数据时返回空待办/空里程碑与 25 分钟 idle 专注。
- `POST /api/portal/workbench/personal-state/actions`
  请求体是带 kind 的动作：
  - `add_todo {id, text}`、`toggle_todo {id, done}`、`delete_todo {id}`
  - `add_milestone {id, title, target_date}`、`delete_milestone {id}`
  - `focus_start`、`focus_pause`、`focus_reset`、`focus_set_duration {minutes}`
  返回动作后的完整 `personal-state`；操作幂等（对不存在/重复 id 不报 500）。

前端不整份 PUT 待办/里程碑，避免旧标签页整份覆盖；每次只发送一个动作。
账号级数据以服务端为准，请求失败时保留当前界面并在卡片上显示错误与重试。

## 前端接线

- 新增 `useWorkbenchPersonalState` composable：页面加载时 GET 一次，提供 todos/milestones/focus
  与动作函数（请求中/失败状态）；页面重新可见（`visibilitychange`/`focus`）时重新 GET，
  不要求 WebSocket 实时推送。
- `WorkbenchCanvas` 把 personal state 与回调透传给两张卡片；去掉它们通过
  `update-widget` 写回 `widget.config` 的路径。
- `WorkbenchNotesWidget` 只渲染 props 传入的待办，新增/勾选/删除调用动作接口。
- `WorkbenchFocusCountdownWidget` 用 `ends_at` 和 `server_now_ms` 计算本地每秒显示；
  开始/暂停/重置调用动作接口；里程碑列表也来自 props。
- 配置抽屉里的专注时长同样写账号级 `focus.duration_minutes`，不再写 `widget.config.focus_minutes`。
- 模板不再生成演示待办/里程碑：`createDefaultWidget` 的 notes 默认 `items: []`，
  focus_countdown 默认无里程碑、`focus_minutes` 用账号级状态；空状态由卡片自身提示。
- 旧布局里的 `config.items` / `config.milestones` / `config.focus_minutes` 不再由前端读取；
  后端读取/保存布局时会先按上述修订策略做一次性迁移，再归一化为空配置。

## 错误处理

- Redis 不可用或接口失败：两张卡片显示「数据暂时不可用，点击重试」，
  不显示模板占位，不阻塞工作台其他卡片。
- 404/校验错误：显示后端 detail；动作失败不乐观吞掉。前端可先不改本地，成功后用服务端返回更新。
- 401 沿用现有 axios 拦截。

## 测试

- 后端：待办 CRUD、勾选/删除幂等、里程碑 CRUD、用户隔离、上限与非法日期/文本、
  番茄钟 start/pause/reset/finish 的时间计算、`server_now_ms`、Redis 故障映射。
- 前端：工作台契约测试（不再走 `update-widget` 持久化这两张卡、改用新 composable/API），
  以及 `vue-tsc -b` 和模板编译检查。
- 不跑全量测试，不执行 `./dev.sh` 或数据库迁移（本次无 DB 迁移）。

## 不做

- 不做待办按天归档/顺延；不做里程碑提醒、重复任务、跨账号共享。
- 不迁移旧的账号级共享 Redis key；不把旧 `widget.config` 长期作为数据源（只做一次性迁移）；
  不做 WebSocket 实时同步。
