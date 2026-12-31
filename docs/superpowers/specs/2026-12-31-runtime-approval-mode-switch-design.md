# 生成中切换审批模式（运行时即时生效）设计

**需求（用户原话）：**「会话生成中，目前输入框禁用了这个，是不是可以放开这个；如果会话生成中，放开后，我们本来是 请求申请，然后我改成自动审批，会生效吗？不然请求审批中一直弹确认很烦。」
**用户已确认：** 方案二（前端放开 + 后端运行时实时生效）；生成中也允许切「无人值守」，保留二次确认。

---

## 1. 问题

1. 前端 `ChatInput.vue` 的 `isInteractionLocked = isProcessing || isSubmitting` 同时禁用了审批模式按钮、`toggleApprovalMenu`、`confirmUnattendedApproval`。
2. 后端 `approval_mode` 是**每轮请求**经 `permission_options` 传入，runner 构造工具实例时写入 `self.approval_mode` 并固化；`check_permissions` 只读实例字段，没有运行时读取会话状态路径，也没有运行中修改模式的后端接口。因此只放开前端按钮不会让当前这一轮生效。
3. 生成中停在「请求批准」的确认卡片已经在等待用户点击；模式切换后即便后续调用不再弹，那张卡仍要手点。

## 2. 方案

新增「当前轮运行时审批模式覆盖」：

- **存储**：`app/services/ai/runtime/agentscope/runtime_approval_mode.py`
  - 覆盖键 `{prefix}:{user_id}:runtime_approval:{conversation_id}` → JSON `{mode, epoch}`；
    轮次键 `...:runtime_approval_turn:{conversation_id}` → JSON `{epoch, base}`；TTL 均 24h；
  - 每轮开始 `begin_turn` 用 Lua 原子完成：epoch+1、记下本轮基准模式（请求体固化的
    `permission_options.approval_mode`）、删除覆盖。旧覆盖 epoch 不匹配即自动失效，
    清理失败也不会把上一轮的放宽带进下一轮（fail-closed）；
  - Redis 优先、进程内存兜底，读失败回退为**实例固化值**（fail-closed，不会因读不到覆盖而放宽）。
  - 覆盖按「本会话 → 父会话（子智能体委派场景）」顺序取第一个有效值。
- **写入口**：`POST /api/v1/chat/conversations/{conversation_id}/approval-mode`
  - body：`approval_mode`（目标）、`from_approval_mode`（前端当前值）、可选 `instance_id`；
  - 校验合法值；校验会话归属当前用户（复用 `_conversation_belongs_to_user`）；
  - **只允许放宽**：严格度 deny < ask < allow < unattended，目标必须比「请求里的 `from_approval_mode`」「本轮基准模式」「当前生效覆盖」都更宽松，否则 `400`；生成中收严请在生成结束后切换；
  - 写入用 Lua 脚本原子「比较并设置」，并发下较低目标无法覆盖已写入的较高目标；
    返回**最终生效模式**（并发下可能是存储里已有的更宽松值），前端据此展示与自动确认；
  - 重试幂等：目标已等于当前生效覆盖且不违反任何基准时返回 200（`applied: false`）。
- **生效**：`AgentScopeRuntimeTool.check_permissions` 与 `AgentScopeNativeApprovalTool.check_permissions` 开头解析
  `effective = 运行时覆盖 ?? self.approval_mode`，方法体内全部改用 `effective`。原有硬性 DENY
  （禁用工具、黑名单、dangerous、越权、不可静态解析的删除目标）优先级不变；只放宽，不收严。
- **新一轮重置**：`ContextStep` 每轮调用 `runtime_approval_modes.begin_turn`（独立于挂起快照清理的 try，
  失败不影响主流程），推进 epoch 并记录本轮基准；`_clear_conversation_runtime_state` 也在独立 try 里推进 epoch。
  下一轮按请求体 `permission_options.approval_mode` 重新固化，避免旧覆盖盖住用户此后改回的模式。
- **已挂起确认的自动放行**：
  - `check_permissions` 每次返回非终态决策时，在工具实例上记录 `auto_confirm_modes`，并按工具名暂存到当前 `AgentContext` 的私有属性（事件流拿到的是 `RuntimeToolSpec`，读不到工具实例，必须从上下文取）：哪些模式下这条确认本来就不会弹。
    - 普通 ASK → `["allow", "unattended"]`；
    - 可静态解析目标的删除保护 ASK → `["unattended"]`；
    - 不可静态解析的删除保护 ASK → `[]`（`unattended` 下是 DENY，绝不能自动允许）；
    - 浏览器 guarded ASK → `["unattended"]`；
    - NativeApprovalTool 的 ASK / `PASSTHROUGH`（引擎随后会落成 ASK，Bash/Write/Edit 主路径）与末尾 ASK → `["allow", "unattended"]`。
  - `event_stream.py` 的确认事件新增 `auto_confirm_modes` 字段；前端 `PendingToolPermission` 抄下该字段。
  - 前端生成中切换成功后，扫描本页待确认卡片，`auto_confirm_modes` 包含新模式且 `status === "pending"` 的，
    复用 `confirmPendingPermission(msg, true, "once")` 逐条自动确认（等上一条恢复流结束再处理下一条）。
    切换响应之后才到达的卡片由 `watch(runtimeAutoConfirmSignature)` 补扫（仅在本轮运行时放宽期间、且仍在本会话）；
    「窗口过期/无权 session 等 DENY」不会挂起；删除保护在 allow 下不会出现在自动列表里。
  - 不自动确认「外部执行」（非权限确认）与任何 `auto_confirm_modes` 不含新模式的卡片。
- **前端放开**：
  - `ChatInput.vue`：审批按钮不再随 `isInteractionLocked` 禁用；`toggleApprovalMenu` 去掉锁判断；
    生成中菜单仍可打开，但更严格或相同的选项禁用并标注「生成中仅可放宽」；`confirmUnattendedApproval`
    不再被生成锁拦截（二次确认弹窗保留）。
  - `utils/approvalMode.ts` 新增共享判定 `isApprovalModeWidening(current, next)`，前后端同口径；
  - `EmbedChat.vue`：`@update:approval-mode` 改为处理器。生成中（与 ChatInput 锁定口径一致：
    `isProcessing || remoteRunBusy || recoveryLocking || pendingPermissionLocking || sendLocked`）
    时先 POST 新接口，成功后才更新 `config.approvalMode`（取服务端返回的生效模式）+ `saveRoutingSettings()`
    并触发自动确认扫描；失败弹提示且不改本地状态。空闲时维持原有「只改本地、下轮请求携带」的路径。
    请求带会话和序号：响应回来时若已切会话、组件卸载、或又发起了新的切换，则整次结果作废。
  - 自动确认不改变「刷新后不持久化 unattended」等既有规则。

## 3. 边界与已知限制

- 生成刚开始、服务端尚未进入本轮 `ContextStep` 的极短窗口内切换，覆盖可能先被写入又被本轮
  `begin_turn` 的 epoch 推进作废，导致这一次切换不生效（需再切一次）。这是前端 `isProcessing`
  早于服务端建轮造成的已知窗口。
- 自动确认元数据按工具名暂存在 `AgentContext._pending_auto_confirm_modes`（事件流拿到的是
  `RuntimeToolSpec`，读不到工具实例）；ask 模式下同名工具串行，实际不会并发覆盖。
  每次权限判定都会额外读一次 Redis（耗时随往返波动），未做缓存优化。
- Redis 不可用时覆盖只写进程内存，跨 worker 不保证生效；`set` 已返回成功但仅本进程可见的场景
  沿用了 `session_permission_grants` 的兜底口径。

- 生成中**不能收严**（ask/allow → deny、allow → ask 等）：即时收严涉及运行中并发批次与挂起语义，v1 由前端禁用 + 后端 400 双重拒绝。
- 未改浏览器面板独立的 `guarded` / `autopilot` 语义。
- 未改「本会话总是允许」（session grant）链路。
- 切换接口不要求会话锁；只写共享存储。
- Redis 不可用时覆盖只在当前进程内存生效（与 session grant 同一兜底口径），切换结果可能不跨 worker。

## 4. 测试

- `tests/ai/runtime/test_runtime_approval_mode_switch.py`：store 写读清、放宽判定、有效模式解析（自身/父会话/回退）、
  两类工具在覆盖下 check_permissions 生效、`auto_confirm_modes` 各类 ASK 取值、不可解析删除在 unattended 仍 DENY。
- `tests/api/v1/test_chat_runtime_approval_mode.py`：非法模式 400、收严 400、缺少当前值 400、放宽成功写入、会话不属于当前用户 404、未登录 401（复用依赖）。
- `tests/frontend/test_runtime_approval_mode_contract.py` + `tests/frontend/runtime_approval_mode.mjs`：
  `isApprovalModeWidening` 行为、ChatInput 按钮不再被 `isInteractionLocked` 禁用、生成中收严项禁用、
  二次确认生成中可确认、EmbedChat 生成中走接口且成功后更新并自动确认、`auto_confirm_modes` 字段链路。
- 更新因新行为而失效的既有断言：`tests/frontend/test_unattended_approval_mode_contract.py` 中
  「交互锁关闭弹窗并拦截确认」两处。
