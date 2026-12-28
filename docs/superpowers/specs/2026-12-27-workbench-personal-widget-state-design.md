# 工作台个人卡片数据改为按用户 + widget id 隔离

- 状态：已确认实施（2026-12-27）
- 关联：[账号级个人卡片 Redis 设计](./2026-12-26-workbench-personal-cards-redis-design.md)

## 背景

「今日关键待办」和「专注与里程碑」目前按账号共享一份 Redis 数据：同账号下所有
`notes` / `focus_countdown` 卡片读同一份待办、里程碑和番茄钟。多张卡片应各自
拥有独立数据，不能通过复制卡片或新建视图意外共享。

## 存储口径

- Redis key 继续按 Hash（待办、里程碑）和 JSON String（专注状态）组织，但在
  user id 后再加 widget id：
  - `agent:workbench:personal:todos:{user_id}:{widget_id}`
  - `agent:workbench:personal:milestones:{user_id}:{widget_id}`
  - `agent:workbench:personal:focus:{user_id}:{widget_id}`
- user id 始终取当前登录态，客户端只传 widget id；`widget_id` 必填、1~64 字符。
- 同一用户同一 widget id 在不同视图里仍共享（按用户 + widget id 的语义）；
  复制卡片/视图/套用模板会生成新 widget id，新卡从空状态开始；撤销恢复原 id
  时原数据仍可读。
- 不自动迁移旧的账号级 key，也不把它作为 fallback：旧的共享数据无法无歧义地
  分配给某一张卡；旧 key 保留在 Redis，不再被新接口读取。
- 现有单 widget 内的并发语义（WATCH/MULTI、容量上限、幂等）不变，只是 key 多
  了 widget id。

## 接口

- `GET /api/portal/workbench/personal-state?widget_id=<id>`
- `POST /api/portal/workbench/personal-state/actions`，请求体增加必填 `widget_id`
- 返回结构不变：`{todos, milestones, focus, server_now_ms}`。

## 前端

- `useWorkbenchPersonalState(widgetId)` 同时按当前 user id 与 widget id 建立/缓存
  独立状态；待办/专注组件在自身 setup 中用自己的 `widget.id` 调用，不再由页面
  统一挂一份 personal state 再透传。
- 每个 widget 独立加载、重试、错误提示、action queue 与 visibility/focus 刷新。
- 组件卸载后保留纯内存状态（撤销恢复同一 id 可直接展示后重新加载），重新挂载
  时再拉服务端快照。
- 配置抽屉里的专注时长改为读取/写入对应 widget 的 state，不再写入
  `widget.config.focus_minutes`。

## 旧配置清理

`widget.config.items`、`widget.config.milestones`、`widget.config.focus_minutes`
是迁移前的演示/旧数据，不属于新数据源。后端布局白名单归一化时丢弃这些字段
（notes / focus_countdown 归零 config），防止旧演示内容继续透出。

为避免升级后静默丢数据，读取/保存旧布局时会在丢弃前做一次性迁移：把旧 config
中的待办、里程碑、专注时长写入对应的 per-widget Redis key。迁移只在目标 key
为空时进行，每个数据族使用独立迁移标记保证幂等；新 key 已有数据时绝不覆盖，
迁移标记有效期内也不会在用户清空新数据后重新迁回旧配置。该策略已于 2026-12-28
同步修订 [2026-12-26 账号级个人卡片设计](./2026-12-26-workbench-personal-cards-redis-design.md)，
覆盖其中“旧布局配置不迁移”的旧口径。

## Review 后补充

- `POST /personal-state/actions` 先校验 `widget_id` 属于当前用户已保存布局中的
  `notes` / `focus_countdown` 卡片（不匹配返回 404），阻止任意 id 无限扩张
  Redis；读取接口不新增每卡 DB 查询。
- 专注配置抽屉打开时捕获当前 widget 的时长基线，只比较用户相对基线的实际改动；
  不再拿保存时的实时 state 当基线，避免加载/其他标签页刷新后误覆盖时长。
- 动作仍要求 `loaded` 成功过，但允许在已 loaded 后的 `loading` 刷新期间提交；
  在途 GET 会因 `actionEpoch` 变化被丢弃。未 loaded 时先等待 `load()`。
- 编辑态（含新增/复制但尚未保存的卡片）修改的时长先挂起，
  `saveEditMode` 成功后再写个人状态；取消编辑/重置布局时清空挂起值，避免
  尚未写入布局的 widget 被归属校验拒绝。

## Review 后补充 2（2026-12-28）

- **活跃 TTL 续期**：个人卡片 key 及旧配置迁移标记使用 180 天活跃 TTL；读取布局
  时按用户节流（默认 1 小时）刷新当前布局内所有 personal widget 的 TTL，保存/重置
  布局时在事务提交后刷新所有当前卡片并给被移除卡片设 7 天短 TTL；不再只在新增/
  恢复卡片时续期。
- **TTL 与 DB 事务一致性**：保存/重置布局的 Redis 副作用绑定 SQLAlchemy
  `after_commit`，事务回滚或提交失败时不提前修改 TTL；轻量测试假 Session 仍降级为
  立即执行。旧配置迁移在覆盖 layout_json 前完成；检测到旧配置但 Redis 不可用时
  返回 503，避免覆盖旧数据。
- **归属校验缓存**：布局提交后同步写入
  `agent:workbench:personal:layout-widgets:{user_id}`（仅包含 personal widget 的
  id→type 映射，7 天 TTL）；个人状态读取/动作先查该缓存，命中时不再为每张卡读取
  整份布局。缓存与 `agent:workbench:personal:layout-version:{user_id}` 高水位版本配套，
  只有缓存版本等于高水位才可命中；缓存缺失或找不到目标 widget 时回源 DB 校验并用
  布局版本条件回填，较旧 DB 快照不能覆盖较新缓存，读接口不再承担每卡整份布局 DB
  查询。
- **旧配置迁移安全**：旧 config 中被丢弃的待办/里程碑/专注时长按上述口径迁移，
  旧 item id 不符合新白名单时生成合法新 id；新 key 非空时只补迁移标记不写入。
- **单调版本门控**：布局状态版本为 `(portal_workbench_layouts 自增 id, revision)`；
  重置删除行时以旧行 id + revision+1 作为墓碑版本，下一次首次保存的新行 id 更大，
  因此保存、重置、重置后再保存在同一用户内仍单调。提交后的 TTL/映射同步与缓存回填
  都以该版本做原子比较写入：相同版本允许幂等重试，旧版本整批拒绝，不能再把已移除
  卡片恢复为 180 天或把旧映射写回缓存。

## 验证

- 后端服务测试：同 user 不同 widget 隔离、同 widget 不同 user 隔离、动作只改
  当前 widget；旧 account-level key 不读取。
- Portal API 测试：widget_id 必填并传给服务；缺失/空值拒绝。
- 布局归一化测试：旧的 items/milestones/focus_minutes 被清掉。
- 前端契约：两个组件各自用 `widget.id` 调 composable；画布不再透传 personal；
  GET 带 widget_id；action body 带 widget_id；配置抽屉读写当前 widget 的 state。
