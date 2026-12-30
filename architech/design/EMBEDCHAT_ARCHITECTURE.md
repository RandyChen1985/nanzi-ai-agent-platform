# EmbedChat 前端架构与模块索引

> 适用页面：`/embed/chat`（路由名 `EmbedChat`）
> 代码基线：`45334984`、`a96c491f`（分支 `dev-agentscope-mcp2.x`）
> 面向读者：前端维护者、评审者、需要定位 EmbedChat 行为的后端同学
> 文档定位：讲**当前实现怎么组织、状态归谁、事件怎么流、改动该看哪里**；宿主接入协议、Ticket 签发、PostMessage 字段和多语言示例请看 [嵌入式组件集成指南](../../docs/md/embed_integration_guide.md)，本文不重复维护那份对外协议。
>
> 注意：早期的 [embed-web.md](./embed-web.md) 只是概设草图，其中 `show_logs`、`welcome`、`primary_color` 等参数与当前实现不一致；涉及当前 EmbedChat 请以本文和代码为准。

## 0. 一页速查

| 想改什么 | 先看哪里 |
|---|---|
| 路由、页面入口、整体启动 | [router/index.ts](../../frontend/src/router/index.ts)、[EmbedChat.vue](../../frontend/src/views/EmbedChat.vue) 的 `onMounted` / `initChat` |
| Ticket / Token / 宿主下发凭据的校验 | [useEmbedAuth.ts](../../frontend/src/composables/embed/useEmbedAuth.ts) |
| 宿主 PostMessage、主题同步、宿主快捷提问 | [useEmbedHostBridge.ts](../../frontend/src/composables/embed/useEmbedHostBridge.ts) |
| 会话列表、筛选、置顶、删除、导出 | [useEmbedHistory.ts](../../frontend/src/composables/embed/useEmbedHistory.ts) |
| 用户发送一条消息、SSE 流处理 | [useEmbedSendMessage.ts](../../frontend/src/composables/embed/useEmbedSendMessage.ts) |
| 刷新/切页后的续显、恢复卡片、运行态收敛 | [useEmbedStreamRecovery.ts](../../frontend/src/composables/embed/useEmbedStreamRecovery.ts) |
| 权限确认、外部执行、业务确认、用户提问卡 | [useEmbedInteractiveActions.ts](../../frontend/src/composables/embed/useEmbedInteractiveActions.ts) |
| 智能体锁定、路由模式、模型白名单与覆盖 | [useEmbedRoutingAndAgents.ts](../../frontend/src/composables/embed/useEmbedRoutingAndAgents.ts) |
| 数据集 / 知识库 / 技能 / MCP 的会话资源范围 | [useEmbedResourceScope.ts](../../frontend/src/composables/embed/useEmbedResourceScope.ts) |
| 系统快捷指令与 `/new`、`/history` 等命令 | [useEmbedSlashCommands.ts](../../frontend/src/composables/embed/useEmbedSlashCommands.ts) |
| 固化报表编辑、预览、运行 | [useEmbedSavedReport.ts](../../frontend/src/composables/embed/useEmbedSavedReport.ts) |
| 服务端浏览器、网页预览、截图追问 | [useEmbedBrowserPanel.ts](../../frontend/src/composables/embed/useEmbedBrowserPanel.ts) |
| 引用浮层、RAG 原文、工具输出、画布、生成文件预览 | [useEmbedCitationsAndPreview.ts](../../frontend/src/composables/embed/useEmbedCitationsAndPreview.ts) |
| 工作区 / 产物 / 记忆 / 调用统计 / 我的沙箱抽屉 | [useEmbedSandboxPanels.ts](../../frontend/src/composables/embed/useEmbedSandboxPanels.ts) |
| 完整执行链路弹窗 | [useEmbedTraceModal.ts](../../frontend/src/composables/embed/useEmbedTraceModal.ts) |
| 智能体消息渲染、重生成、反馈、切片交互 | [EmbedAgentMessage.vue](../../frontend/src/components/embed/EmbedAgentMessage.vue) |
| 输入框、附件、快捷指令栏、沙箱状态 | [ChatInput.vue](../../frontend/src/components/embed/ChatInput.vue) |
| 会话切换 / 新建 / 换身份的状态复位 | `EmbedChat.vue` 的 `resetConversationScopedState`、`resetSessionForIdentityChange` |
| 回归防线 | [tests/frontend](../../tests/frontend) 中的 `*embed*contract*.py`、[tests/CHECKLIST.md](../../tests/CHECKLIST.md) |

## 1. 重构演进与总体架构

### 1.1 两个提交做了什么

| 提交 | 主题 | 结构变化 |
|---|---|---|
| `45334984` | Phase 1：分批拆分并加固认证、流式恢复与并发安全 | 从页面中抽出 `EmbedChatHeader`、`EmbedCommandModal`、`EmbedHelpGuideModal`、`EmbedStateOverlays`、`EmbedTraceModal`、`EmbedUserMessage`；新增 `useEmbedAuth`、`useEmbedAutoScroll`、`useEmbedHistory`、`useEmbedHostBridge`、`useEmbedInteractiveActions`、`useEmbedResourceScope`、`useEmbedSavedReport`、`useEmbedSendMessage`、`useEmbedStreamRecovery`、`useEmbedTraceModal`、`useEmbedWelcome`；新增 `types/embedChat.ts`、`utils/embed/*`、`styles/embedChatMarkdown.css`、`utils/authRecovery.ts` |
| `a96c491f` | Phase 2：剩余模块拆分并加固身份与并发安全 | 新增 `EmbedAgentMessage.vue`；新增 `useEmbedBrowserPanel`、`useEmbedCitationsAndPreview`、`useEmbedRoutingAndAgents`、`useEmbedSandboxPanels`、`useEmbedSlashCommands`；同步契约测试、补强跨身份/多实例/并发场景并更新 `tests/CHECKLIST.md` |

> 目录中的其余 Embed 组件（如 `ChatInput`、`ChatCanvas`、`BrowserPanel`）并非这两次提交才存在。两个提交主要解决的是**把长期堆在 `EmbedChat.vue` 里的编排与领域状态拆出去**，以及拆分过程中暴露的身份、流式归属和并发问题。

### 1.2 分层

```mermaid
flowchart TB
    Host["宿主页面 / 小程序 WebView"] -->|"URL 参数、ticket/token、postMessage"| Shell["EmbedChat.vue：页面壳与唯一编排中心"]
    Shell --> Compose["17 个 useEmbed* composable"]
    Shell --> Views["Embed 组件 + 共享组件"]
    Shell --> Infra["types / utils / styles"]
    Compose --> Views
    Compose --> API["FastAPI：认证、历史、聊天 SSE、stream-events"]
    Views -->|"props / emits"| Shell
```

| 层 | 代表 | 职责 |
|---|---|---|
| 路由入口 | [router/index.ts](../../frontend/src/router/index.ts)、[EmbedLayout.vue](../../frontend/src/layouts/EmbedLayout.vue) | `/embed/chat` 属于嵌入布局，懒加载 `EmbedChat.vue`；路由本身不承担 Embed 鉴权，页面自行处理显式凭据 |
| 页面壳 | [EmbedChat.vue](../../frontend/src/views/EmbedChat.vue) | 唯一路由页面；持有共享核心状态、生命周期、初始化、会话指针、布局与各模块回调接线 |
| 领域 composable | [composables/embed](../../frontend/src/composables/embed) | 把发送、恢复、鉴权、资源、浏览器等逻辑封装为函数；接收壳层传入的 ref 和回调，返回状态与动作 |
| 视图组件 | [components/embed](../../frontend/src/components/embed)、共享 `components/` | 纯渲染与局部交互；把用户动作通过事件回传给壳层或其父组件 |
| 基础设施 | [types/embedChat.ts](../../frontend/src/types/embedChat.ts)、[utils](../../frontend/src/utils)、[embedChatMarkdown.css](../../frontend/src/styles/embedChatMarkdown.css) | 数据类型、SSE 分派、恢复规划、身份/存储辅助、Markdown 与主题 |

### 1.3 目录快照

在本次文档基线中：

- [frontend/src/views/EmbedChat.vue](../../frontend/src/views/EmbedChat.vue)：约 6,560 行，仍是页面壳和总编排。
- [frontend/src/components/embed](../../frontend/src/components/embed)：38 个 `.vue` 文件（其中 `ExpertCapsule.vue`、`MessageArtifactsDrawer.vue` 当前未被引用），另有 `tourSteps.ts`。
- [frontend/src/composables/embed](../../frontend/src/composables/embed)：17 个 Embed 专用 composable。
- [EmbedAgentMessage.vue](../../frontend/src/components/embed/EmbedAgentMessage.vue)：约 820 行，承接了智能体消息的渲染与交互聚合。

```text
frontend/src/
├── views/EmbedChat.vue                 # 路由页面：壳 + 编排
├── layouts/EmbedLayout.vue             # 嵌入布局
├── components/embed/                   # 38 个 Embed 组件
├── components/                         # 与平台复用的聊天组件
├── composables/embed/                  # 17 个 Embed composable
├── types/embedChat.ts                  # Message / ChatFile / LogEntry 等类型
├── types/markdownTheme.ts              # 9 套 Markdown 主题类型
├── styles/embedChatMarkdown.css        # Markdown 主题与消息样式
└── utils/embed/                        # Embed 专用小工具
```

## 2. 启动、鉴权与初始化

### 2.1 路由与挂载

- 路由定义在 [router/index.ts](../../frontend/src/router/index.ts)：`/embed` 下的子路由 `chat`，`name: 'EmbedChat'`，组件懒加载 [EmbedChat.vue](../../frontend/src/views/EmbedChat.vue)。
- 元信息为 `meta: { public: true, title: '嵌入式对话' }`。`public` 只表示不依赖门户登录守卫；真正能否聊天仍由页面内的 Ticket / Token / 会话校验决定。
- `EmbedLayout` 只提供嵌入页所需的最小布局；页面的历史侧栏、顶栏、欢迎页、输入区、面板等都是 `EmbedChat.vue` 自己组织的。

### 2.2 挂载阶段（`onMounted`）

1. 写入构建版本标记，读取 URL 的 `instance_id`；**先落实例维度再读偏好**，避免同页多实例首帧套用另一实例的主题。
2. 清理没有用户身份的旧会话键、旧草稿快照键；绑定登录失效/恢复、`resize`、在线/离线、可见性、`message` 等全局事件。
3. 注册 `window.message`，统一交给 `useEmbedHostBridge.handlePostMessage`；鉴权相关消息再由壳层回调到 `useEmbedAuth` / `initChat`。
4. 处理 URL 凭据、宿主 `INIT_CONFIG`、`sessionStorage` 会话令牌、同源 Cookie 等认证来源；具体换票和校验由 `useEmbedAuth` 完成。
5. 在凭据落定后进入 `initChat`：校验凭据、确定当前身份、校验会话归属、处理预览/强制新会话、加载历史与首屏恢复、加载资源与路由偏好、模型候选、快捷指令等。
6. 首屏骨架会一直保持到“会话确定 + 首屏历史 + 恢复快照”落地，避免中间闪一下欢迎页。

### 2.3 凭据来源与认证状态

`useEmbedAuth` 是认证入口，它同时管理“凭证意图”（本次到底拿着 ticket、token，还是依赖宿主下发）和失败原因，避免不同来源互相覆盖。

| 来源 | 形态 | 说明 |
|---|---|---|
| URL Ticket | `?ticket=...` | 一次性票，兑换 `/api/v1/embed/tickets/exchange`；失败不会再拿同一次票重试 |
| URL Token | `?token=...` | 显式 Bearer/短期令牌，经 `/api/portal/auth/user_apikey` 等接口校验 |
| 宿主下发 | `INIT_CONFIG` | 宿主通过 PostMessage 传入 token / ticket / instance / theme 等配置 |
| 本 tab 会话令牌 | `sessionStorage` 的 `nzi_embed_session_token[:<instance>]` | 短期、可吊销的嵌入会话令牌；不把长期 API Key 落到 `localStorage` |
| 同源 Cookie | 嵌入会话 Cookie | Ticket 兑换成功后可用；无显式凭据时由认证流程校验 |

关键约束：

- **显式 ticket / token 失败时 fail-closed**，保留真实原因并清掉旧凭据，不能悄悄改用 Cookie 或旧 token 继续聊天。
- URL 凭据只在会话令牌持久化/会话就绪后清理；`preview=1` 不写会话指针。
- `INIT_CONFIG` 的接收与认证处理分开：宿主桥接负责来源信任与消息分派，`useEmbedAuth` 负责凭据落定，最终再由壳层 `applyInitConfigPayload` 更新布局/资源/路由现场。

认证失败会映射为可区分的 `AuthFailureReason`，由 `EmbedStateOverlays` 展示并同步给宿主：

| 原因 | 含义 |
|---|---|
| `invalid_ticket` | Ticket 无效、过期或已被核销 |
| `origin_not_allowed` | 宿主来源不在允许列表，需检查接入配置 |
| `missing_token` / `invalid_token` | 缺 token 或校验未通过 |
| `no_session` | 没有可用会话凭据 |
| `validation_failed` | 校验过程中的其他失败 |

### 2.4 `initChat` 的会话确定顺序

1. 等待在途的凭据核销/校验，避免普通初始化抢在 `INIT_CONFIG` 或 ticket 流程前启动。
2. `beginAuthAttempt()` 发起一次新的尝试；旧的认证回调、旧的 `initChat` 通过代次失效。
3. 校验 token。成功后记录当前用户并计算身份键；失败则根据是否显式凭据选择失败原因。
4. 与 `activeIdentityKey` 比较。**首次确立身份**只登记，不清现场；确认是**换用户**才调用 `resetSessionForIdentityChange`。
5. 解析会话来源：宿主指定的 `requestedConversationId`、URL/本地会话指针、`new=1`、`preview=1`。优先做归属校验与边界处理。
6. 加载历史，恢复流式快照/运行态；再初始化资源范围、路由与智能体、模型、快捷指令等。各模块的刷新顺序和回调由壳层显式接线。

## 3. 核心运行态与隔离边界

### 3.1 状态归谁

本重构没有引入新的全局状态库。核心状态仍在 `EmbedChat.vue` 的 setup 作用域中创建，通过 `useEmbedXxx(options)` 传入各 composable，composable 返回状态与动作。它不是一个“各自为政的 17 个 store”，而是**一个页面壳 + 多个闭包模块**。

| 状态 | 归属 | 说明 |
|---|---|---|
| `messages`、`lastAgentMessage`、`displayMessages`、`isProcessing`、`userInput`、`conversationId` | `EmbedChat.vue` | 消息渲染、发送互斥、输入内容和当前会话都由壳层共享 |
| 当前用户、身份键、布局、历史侧栏开关、各面板显隐 | `EmbedChat.vue` | 跨模块共享，必要时按身份或会话复位 |
| 认证意图、失败原因、ticket 兑换与 token 校验 | `useEmbedAuth.ts` | 需要严格区分凭据来源和失败原因 |
| 会话列表、游标、过滤、置顶、删除 | `useEmbedHistory.ts` | 历史请求有独立的序号与 `AbortController` |
| 流式快照、续显游标、恢复卡、运行状态轮询 | `useEmbedStreamRecovery.ts` | 与发送模块共用运行态，但恢复逻辑独立 |
| 智能体目录、模型候选、路由偏好 | `useEmbedRoutingAndAgents.ts` | 多请求源，均带请求代次 |
| 浏览器、引用、画布、资源范围、沙箱面板、报表运行 | 各自的 `useEmbed*` | 需要同时遵守会话级和身份级复位 |

### 3.2 会话级状态：`@conversation-scoped`

切会话、新建会话、丢弃会话视图、换身份共用 `resetConversationScopedState()`。会话级状态即使声明在模块顶层，语义上也只属于“当前会话”；漏清一次就可能出现串会话、输入框永久锁死、恢复卡显示别人进度等问题。

约定：

- 在会话级状态旁标 `// @conversation-scoped: <name>`。
- 该状态必须在 `resetConversationScopedState()` 中被清理；若由专用函数清理，需在 `tests/frontend/test_conversation_scoped_state_registry_contract.py` 的专用函数映射里登记。
- 契约测试会扫描标记并验证复位；`activeStreamDraft`、`streamReplayCursor`、`streamReplayPrimed`、`recoverySyncedEventCount`、`isProcessing`、`abortController`、`streamInFlight` 等历史高危项是强制登记项。
- 复位有顺序要求，例如先设 `isProcessing = false` 再 `resetStallTimer()`；先在途状态失效、`abortController = null`，再复位运行态/恢复卡，避免在途回调写进刚清空的状态。

### 3.3 身份级状态：`resetSessionForIdentityChange`

换用户时不是“换一个存储键”，而是把上一位用户的界面现场整个丢掉。当前入口是 `resetSessionForIdentityChange(nextIdentityKey)`：

1. 调用 `resetConversationScopedState()`，停流、清续显三元组、恢复卡、运行态轮询与锁。
2. 清空 `messages`、`conversationId`、`requestedConversationId`；调用 `resetResourceOptionsForIdentityChange()`。
3. 取消上一位用户的会话收尾（不能拿新身份去 finalize 别人的会话），作废历史请求/采用的会话。
4. 清空历史侧栏列表、筛选、置顶；重算欢迎信息中的用户姓名。
5. 复位浏览器面板、输入草稿与附件、数据集挂载、执行链路/统计弹窗。
6. 复位工具输出/引用/RAG 预览/画布（`resetEmbedCitationsForIdentityChange`）以及工作区/产物/记忆/统计/沙箱抽屉（`resetSandboxPanelsForIdentityChange`）。
7. 作废智能体目录、账号偏好、会话路由、模型列表、快捷指令、工作区根路径等在途请求；清空模型候选。
8. 清理宿主业务上下文，审批模式强制回到“请求批准”，清除相关持久化值；最后登记新的 `activeIdentityKey`。

> 上一位用户的会话本身刻意不删除、不 finalize。草稿快照、会话指针和令牌都带身份/实例维度，新身份读不到；用新身份去删除或收尾别人的会话既无权限也容易误伤。

### 3.4 存储隔离

| 数据 | 位置与键 | 隔离维度 |
|---|---|---|
| 正式会话指针 | `localStorage`：`yovole_embed_conv_id:u:<identity>[:<instance>]` | 用户 + 实例 |
| 本标签会话指针 | `sessionStorage`：`nzi_embed_tab_conv_id:u:<identity>[:a:<agentId>][:<instance>]` | 用户 + 标签页 + 智能体 + 实例 |
| 嵌入会话令牌 | `sessionStorage`：`nzi_embed_session_token[:<instance>]` | tab/origin + 实例（同 tab 多个同源 iframe 靠实例分桶） |
| 流式草稿快照 | `sessionStorage`：`nzi_embed_stream_snapshot:u:<identity>:<instanceBucket>:<cid>` | 用户 + 实例 + 会话 |
| 实例化配置 | `configStorageKey(...)` | 优先实例键，兼容回退旧全局键 |

其他边界：

- 身份未知时不会产生会话/草稿键，也不回退读取没有用户维度的旧键；旧键只清理、不读取。
- 指定了智能体（URL `agent_id` / 宿主下发）时，本标签会话指针再叠一层智能体维度，且不写跨标签共享指针，避免平台对话或其他智能体续接到这条嵌入会话。
- `preview=1` 是临时会话：不读正式指针、不写入存储，只存在内存。
- `new=1` 是正式的新会话：强制忽略续接来源，但仍正常落盘；首次建立会话后消费掉，避免之后宿主点历史时又被它清掉。
- 同一个 tab 里的多个同源 iframe 共享 `sessionStorage`，所以“tab 隔离”不等于“iframe 隔离”；多实例必须依赖 `instance_id` 分桶。

### 3.5 并发与归属不变量

EmbedChat 的难点不在单次请求，而在“旧请求晚到”与“多个来源同时想改同一现场”。代码中的代次、令牌、锁不是装饰，改动异步链路时不能绕开。

| 机制 | 主要位置 | 作用 |
|---|---|---|
| `conversationInitializationGeneration` | `EmbedChat.vue` 初始化 | 让旧的 `initChat` / 认证结果失效 |
| `historyRequestSequence`、`historyAbortController` | 历史加载 | 防止旧历史响应覆盖当前会话；切会话可中断请求 |
| `liveWriterToken`、`abortController`、`streamInFlight` | 发送/流式 | 标记当前唯一的流写者，阻止旧流继续写消息 |
| `streamReplayGeneration`、`streamReplayCursor`、`recoverySyncedEventCount` | 恢复 | 续显游标幂等、旧恢复轮询失效、避免重复补事件 |
| `isProcessing`、`remoteRunBusy`、`recoveryLocking`、`pendingPermissionLocking`、`sendLocked` | 发送门禁与交互 | 远程运行/恢复/待确认时禁止并发发送或重复提交 |
| `isSavedReportRunning`、run token | 固化报表 | 防止同一报表并发运行与旧运行结果回填 |
| `allowedAgentsRequestSeq`、`userPortalPreferencesRequestSeq`、`fetchModelsSeq`、`conversationRoutingLoadSequence`、`slashCommandsRequestSeq`、`toolOutputRequestSeq`、`userWorkspaceRootRequestSeq` | 各领域请求 | 换身份/卸载时作废旧身份的在途响应 |

维护原则：

- 任何“请求发出后再写状态”的异步链路，都要有当前请求/会话/身份的归属判断。
- 跨身份刷新时，既要清空 UI 状态，也要**作废在途请求代次**；只清状态而不作废，会让旧响应晚到后把数据写回来。
- 新增自增序号时，命名和行为保持一致；优先复用已有的 `*Seq` / `*Generation` 约定，不要另造一套。
- 搜索入口可用 `Generation`、`Sequence`、`Seq`、`AbortController`、`Locking`、`InFlight`。

## 4. 数据流与关键链路

### 4.1 发送与 SSE

```mermaid
sequenceDiagram
    participant U as 用户
    participant I as ChatInput
    participant V as EmbedChat
    participant S as useEmbedSendMessage
    participant API as POST /api/v1/chat/completions
    participant H as dispatchAgentscopeStreamEvent
    participant R as useEmbedStreamRecovery
    U->>I: 输入并发送
    I->>V: emit("send")
    V->>S: sendMessage / sendPreparedMessage
    S->>API: fetch SSE
    API-->>S: 流事件
    S->>H: 分派事件
    H-->>V: 消息日志 / 时间线 / 交互卡状态
    S-->>R: 节流保存流式快照
    V->>R: 刷新或切页后恢复
    R->>API: stream-events / run-status / history
    R-->>V: 续显正文、恢复卡片、运行状态收口
```

要点：

- 发送入口统一经 [useEmbedSendMessage.ts](../../frontend/src/composables/embed/useEmbedSendMessage.ts)。它负责占位消息、请求体、SSE 读取、流终态、快照获取和特殊发送（沙箱健康报告、续聊指令派发等）。
- SSE 事件交给 [agentscopeSseHandlers.ts](../../frontend/src/utils/agentscopeSseHandlers.ts) 的 `dispatchAgentscopeStreamEvent` 分派。EmbedChat 与 AgentDebug 共用此分派层，不要在组件里另写事件解析。
- 权限卡、外部执行、业务确认、用户提问等交互状态由 [useEmbedInteractiveActions.ts](../../frontend/src/composables/embed/useEmbedInteractiveActions.ts) 结合流事件与历史时间线恢复。
- 发送期间必须遵守忙锁；流归属由 `liveWriterToken` 与相关代次保护，历史/续显不得覆盖正在由活流写入的消息。

### 4.2 刷新、切页与断线恢复

`useEmbedStreamRecovery` 的职责分三层：

1. **草稿快照**：流式进行时以节流方式把当前思考/正文/游标写入 `sessionStorage`；挂载时先还原，终态落库后覆盖并清除。
2. **事件续显**：从 `GET /api/v1/chat/conversation/{cid}/stream-events` 按游标补事件，恢复已输出内容；游标是幂等依据，不能在停止轮询时轻易清空。
3. **运行态收敛**：结合 `GET /api/v1/chat/conversation/{cid}`、`GET /api/v1/chat/history` 和 run-status 轮询，把后台仍在运行、已结束或已失败的轮次收敛成恢复卡片/终态消息。

当前实现中的轮询节奏（基线时，改前先看常量）：快照写节流约 1.5s，续显轮询约 1s，运行恢复收敛约 3s。恢复链路的收入与归属由 generation / 所有者令牌保护，且与 `useEmbedSendMessage` 共享 `streamInFlight`、`abortController` 等运行态。

### 4.3 会话切换、新建与历史恢复

```text
历史侧栏点击 / 宿主指定会话 / 本地指针续接
  → 归属校验（不能加载不属于当前身份的会话）
  → 更新 conversationId
  → resetConversationScopedState()（停流、清续显/恢复卡/锁）
  → 清空消息与旧会话现场
  → fetchConversationHistory（带当前请求序号）
  → 还原草稿快照 / 启动续显与运行恢复
  → 重新加载该会话的资源范围、路由与运行统计
```

- 历史列表的点击、分页、删除、分组操作由 [useEmbedHistory.ts](../../frontend/src/composables/embed/useEmbedHistory.ts) 完成；会话归属校验与真正采用某个会话 ID 仍由壳层把关。
- 新建会话走 `generateNewConversation` / `startNewConversation`，同样先经过统一复位，而不是在组件里各自清 state。
- 宿主指定会话时要保留本次新身份的 `requestedConversationId`，但不能让它覆盖“首次建立身份”的现场；`new=1` 与宿主点历史会话同时出现时以宿主下发的会话为准。
- 续接只发生在当前用户 + 当前实例；指定智能体时再按智能体隔离。

### 4.4 宿主桥接（PostMessage）

桥接入口在 [useEmbedHostBridge.ts](../../frontend/src/composables/embed/useEmbedHostBridge.ts)。它负责来源信任、消息分发、主题应用和宿主侧 UI 信号，不承担业务模块的全部实现。

**宿主 → iframe**：

| 事件 | 用途 |
|---|---|
| `INIT_CONFIG` | 下发宿主实例、凭据、主题、智能体、欢迎文案等配置 |
| `OPEN_SAVED_REPORT` | 请求打开某张固化报表 |
| `SYNC_STATE` | 同步当前宿主/页面状态 |
| `UPDATE_CONTEXT` | 更新业务上下文（页面信息等） |
| `SET_THEME` | 切换主题 |
| `STOP_GENERATION` | 请求停止当前生成 |
| `AUTH_RECOVERED` | 宿主侧恢复认证后通知 iframe 重试 |
| `CLEAR_SESSION` / `RESET_SESSION` | 清理/重置会话 |
| `SEND_COMMAND` | 宿主触发快捷指令 |
| `OPEN_ACCOUNT` | 打开嵌入个人中心 |

**iframe → 宿主**：

| 事件 | 用途 |
|---|---|
| `NANZI_WIDGET_READY` | 组件挂载并可接收消息 |
| `EMBED_VIEW` | 当前嵌入视图（聊天页） |
| `INIT_SUCCESS` / `INIT_FAILURE` | 初始化结果 |
| `AUTH_EXPIRED` | 认证失效 |
| `CONVERSATION_CHANGED` / `CONVERSATION_ACTIVE` | 会话切换或激活信号 |
| `GENERATION_STOPPED` | 生成已停止 |
| `COMPOSER_HEIGHT` | 输入区高度变化，供宿主让位 |
| `ORIGIN_UNVERIFIED` | 收到来源不可验证的消息时的告警 |
| `TOGGLE_TOPBAR` | 请求宿主切换顶栏 |
| `USER_FEEDBACK` | 透传用户反馈 |
| `OPEN_DATA_PORTAL_FULL` | 请求打开完整数据门户 |
| `CONTEXT_UPDATED` | 对 `UPDATE_CONTEXT` / `SYNC_STATE` 的更新回执（`ok`、`applied_keys`、`ignored_keys`、`reason`） |

安全与接线约束：

- 所有入站消息先经 `handlePostMessage` 校验来源信任和消息形状，再按 `config`、`auth`、业务回调分派；不能直接拿 `event.data` 改状态。
- 宿主来源信任由 [embedHostTrust.ts](../../frontend/src/utils/embedHostTrust.ts) 辅助；若宿主配置不完整，页面会通过 `ORIGIN_UNVERIFIED`/日志提示排查。
- “宿主触发”与“用户在页面触发”最终汇入同一动作，但忙碌锁、身份和会话归属检查不能因为入口不同而跳过。
- 完整字段、宿主示例和 ticket 签规范以 [embed_integration_guide.md](../../docs/md/embed_integration_guide.md) 为准。

### 4.5 面板能力的接线

| 能力 | 主要状态 / 动作 | 主要视图 |
|---|---|---|
| 服务端浏览器与网页预览 | `useEmbedBrowserPanel` | `BrowserPanel`、`WebPreviewPanel` |
| 引用、RAG 原文、工具完整输出、画布、生成文件预览 | `useEmbedCitationsAndPreview` | `CitationPopover`、`RagPreviewDrawer`、`ToolOutputDrawer`、`TraceLogViewer`、`ChatCanvas` 及画布子组件 |
| 会话资源范围（数据集/知识库/技能/MCP） | `useEmbedResourceScope` | `ResourceScopeModal`、`SessionResourceScopeBar` |
| 固化报表 | `useEmbedSavedReport` | `SavedReportRunModal`、`DataPortalReportCreateModal` |
| 工作区/产物/记忆/统计/多沙箱 | `useEmbedSandboxPanels` | `WorkspaceBrowserDrawer`、`MyArtifactsDrawer`、`MemoryBrowserDrawer`、`ChatModelCallStatsModal`、`MySandboxesModal`、`DockerTerminalModal`、`K8sTerminalModal` |
| 完整执行链路 | `useEmbedTraceModal` | `EmbedTraceModal` |
| 欢迎页、最近会话、推荐与个人资源 | `useEmbedWelcome` | `WelcomeDashboard`、`PersonalResourcesModal` |
| 功能引导 | `useEmbedTour` + `tourSteps.ts` | `ChatTour` |

## 5. Composable 模块地图

所有文件位于 [frontend/src/composables/embed](../../frontend/src/composables/embed)。每个模块都以 `useEmbedXxx(options)` 形式接收壳层状态和回调，并在返回值中暴露本模块的状态与动作；壳层是唯一的接线处。

### 5.1 认证、会话与外壳

| Composable | 主职责 | 关键接口 / 状态 |
|---|---|---|
| [useEmbedAuth.ts](../../frontend/src/composables/embed/useEmbedAuth.ts) | Ticket / Token 校验、显式凭据意图、失败原因、认证失败视图、宿主 `INIT_CONFIG`、认证恢复 | `validateToken`、`exchangeTicketOnce`、`exchangeTicketAndApply`、`handleInitConfig`、`recoverAuthFromHost`、`hasPermission`、`authFailureReason`、`clearActiveCredentials` |
| [useEmbedHostBridge.ts](../../frontend/src/composables/embed/useEmbedHostBridge.ts) | 宿主 PostMessage 来源信任与分派、主题、宿主快捷提问、固化报表跳转、初始历史信号、报告 composer 高度 | `handlePostMessage`、`applyTheme`、`handleHeaderTap`、`openSavedReportFromHost`、`queueHostPortalQuestion`、`flushPendingHostPortalQuestion`、`setInitialHistorySettled` |
| [useEmbedAutoScroll.ts](../../frontend/src/composables/embed/useEmbedAutoScroll.ts) | 消息容器滚动、自动跟随、到底/到顶提示、锚点显隐、首屏滚动落位 | `messagesContainer`、`isAtBottom`、`showNewMessageHint`、`scrollToBottom`、`settleInitialScroll`、`syncScrollAnchorState` |
| [useEmbedWelcome.ts](../../frontend/src/composables/embed/useEmbedWelcome.ts) | 欢迎卡片、最近会话、首页推荐、工作台首页、个人资源入口 | `welcomeCards`、`welcomeRecentConversations`、`welcomeRecommendations`、`workbenchHome`、`showPersonalResources`、`loadWelcomeCards` |
| [useEmbedTour.ts](../../frontend/src/composables/embed/useEmbedTour.ts) | 功能引导状态、步骤导航、完成/跳过持久化、自动播放 | `active`、`stepIndex`、`steps`、`currentStep`、`resumeOrStart`、`next`、`prev`、`finish`、`skip` |

### 5.2 消息流与交互

| Composable | 主职责 | 关键接口 / 状态 |
|---|---|---|
| [useEmbedSendMessage.ts](../../frontend/src/composables/embed/useEmbedSendMessage.ts) | 发送主流程、`POST /api/v1/chat/completions` SSE、占位消息、系统命令分发、流快照写入、沙箱健康报告、续聊指令派发 | `sendMessage`、`sendPreparedMessage`、`sendMessageInternal`、`captureSendSnapshot`、`addEmbedLogFromStream`、`sendSandboxHealthReport`、`dispatchResumeDirective` |
| [useEmbedStreamRecovery.ts](../../frontend/src/composables/embed/useEmbedStreamRecovery.ts) | 流式快照恢复、`stream-events` 续显、恢复卡状态机、run-status / 历史 / 可见性收敛 | 快照保存与恢复、续显 generation/游标、`/api/v1/chat/conversation/{cid}/stream-events`、恢复轮询 |
| [useEmbedInteractiveActions.ts](../../frontend/src/composables/embed/useEmbedInteractiveActions.ts) | 权限确认、外部执行、业务确认、用户提问卡动作、权限流事件应用 | `applyPermissionStreamEvent`、`confirmPendingPermission`、`revokeSessionPermission`、`submitPendingExternalExecution`、`submitBusinessConfirmation`、`submitUserQuestion`、`handleUserQuestionOptionAction` |
| [useEmbedSlashCommands.ts](../../frontend/src/composables/embed/useEmbedSlashCommands.ts) | 系统/用户快捷指令、RAGFlow 知识库开关、增删改与排序、快捷指令栏提示、系统命令分发 | `fetchSlashCommands`、`addCommand`、`confirmDeleteCommand`、`handleReorderCommands`、`handleSystemCommand`、`invalidateSlashCommandsRequests` |

`/quota`、`/new`、`/history`、`/project`、`/compact` 等系统命令由 shortcut 模块统一分发；命令触发的会话/路由动作仍由壳层或对应领域模块执行，不要让快捷键组件直接改会话状态。

### 5.3 会话内容与面板

| Composable | 主职责 | 关键接口 / 状态 |
|---|---|---|
| [useEmbedHistory.ts](../../frontend/src/composables/embed/useEmbedHistory.ts) | 历史列表、筛选、分页、置顶、分组、点击采用、删除、导出、新建会话、首屏历史归属与请求中断 | `fetchHistory`、`handleHistoryClick`、`handleTogglePin`、`handleDeleteSingleHistory`、`handleExportChatFromSidebar`、`invalidateHistoryFetch`、`groupedHistoryList` |
| [useEmbedResourceScope.ts](../../frontend/src/composables/embed/useEmbedResourceScope.ts) | 数据集 / 知识库 / 技能 / MCP 工具范围、弹窗、草稿、选项拉取、保存以及会话/身份/智能体变化复位 | `loadResourceOptions`、`loadResourceScope`、`saveResourceScope`、`resetResourceScopeForSessionSwitch`、`resetResourceOptionsForIdentityChange`、`invalidateResourceOptionsOnAgentChange` |
| [useEmbedRoutingAndAgents.ts](../../frontend/src/composables/embed/useEmbedRoutingAndAgents.ts) | URL/集成智能体锁定、路由模式与账号/会话偏好、允许智能体、头像、能力横幅、模型白名单与覆盖、手动/自动切换、ChatBI/知识库专家提示、请求代次 | `applyIntegrationAgentLock`、`resolveUrlPinnedAgent`、`allowedAgents`、`chatScopedModels`、`fetchModels`、`loadConversationRouting`、`saveRoutingSettings`、`handleSwitchMode`、`invalidateAgentDirectoryRequests` |
| [useEmbedSavedReport.ts](../../frontend/src/composables/embed/useEmbedSavedReport.ts) | 固化报表编辑、预览、执行、运行参数、运行态锁、旧运行作废 | `openSaveReportModal`、`openEditReportModal`、`handleExecuteSavedReport`、`executeSavedReportWithOptions`、`isSavedReportRunning`、`invalidateSavedReportRuns` |
| [useEmbedBrowserPanel.ts](../../frontend/src/composables/embed/useEmbedBrowserPanel.ts) | 浏览器会话打开/附着/查看 token、空闲计时与保活、409 冲突重试、环境错误、网页预览、截图追问、身份复位 | `browserPanelVisible`、`attachBrowserSession`、`openBrowserPanel`、`keepBrowserActive`、`closeBrowserPanel`、`resetBrowserPanelForIdentityChange`、`getBrowserOpenGeneration` |
| [useEmbedCitationsAndPreview.ts](../../frontend/src/composables/embed/useEmbedCitationsAndPreview.ts) | 工具完整输出抽屉、TraceLogViewer、文件 URL 解析、工作区/生成文件预览、画布、引用浮层、RAG 原文、工作区根路径、身份现场复位 | `openToolOutputDrawer`、`handleWorkspaceFilePreview`、`handleGeneratedFilePreview`、`handleOpenCanvas`、`handleShowCitation`、`openCitationPopover`、`handleViewOriginal`、`resetEmbedCitationsForIdentityChange` |
| [useEmbedSandboxPanels.ts](../../frontend/src/composables/embed/useEmbedSandboxPanels.ts) | 工作区 / 我的产物 / 记忆 / 调用统计 / 我的沙箱抽屉、技能与记忆挂载、可复用结果/产物计数、空会话缓存、身份复位 | `openWorkspaceDrawer`、`openReusableResults`、`openMessageArtifacts`、`openMemorySelector`、`loadReusableResultAvailability`、`loadArtifactCounts`、`resetSandboxPanelsForIdentityChange` |
| [useEmbedTraceModal.ts](../../frontend/src/composables/embed/useEmbedTraceModal.ts) | 完整执行链路弹窗、turn / steps 加载、继续聊天、关闭复位 | `openTraceLogs`、`toggleTurnSteps`、`continueChatFromTrace`、`closeTraceModal`、`resetTraceModalState` |

## 6. 组件地图

### 6.1 页面壳、消息区与导航

| 组件 | 路径 | 作用 |
|---|---|---|
| [ChatHistorySidebar](../../frontend/src/components/ChatHistorySidebar.vue) | 共享组件 | 会话历史列表、筛选、分页、删除、置顶、导出、分享入口；与平台复用 |
| [ShareConversationDialog](../../frontend/src/components/ShareConversationDialog.vue) | 共享组件 | 会话分享弹窗，取数和提交在弹窗内完成，壳层提供目标会话与鉴权头 |
| [EmbedChatHeader](../../frontend/src/components/embed/EmbedChatHeader.vue) | Embed 目录 | 嵌入页顶栏：历史入口、会话标题、活跃运行、快捷指令、设置、浏览器、全屏、帮助、账号入口；移动端收进“更多” |
| [SessionResourceScopeBar](../../frontend/src/components/embed/SessionResourceScopeBar.vue) | Embed 目录 | 当前会话资源范围的常驻摘要与打开入口 |
| [ActiveRunsPopover](../../frontend/src/components/chat/ActiveRunsPopover.vue) | 共享组件 | 进行中会话/任务列表与终止、跳转、刷新动作 |
| [WelcomeDashboard](../../frontend/src/components/embed/WelcomeDashboard.vue) | Embed 目录 | 空会话欢迎区：欢迎卡、最近会话、推荐、工作台/个人资源入口 |
| [EmbedUserMessage](../../frontend/src/components/embed/EmbedUserMessage.vue) | Embed 目录 | 用户消息气泡、附件缩略图、用户侧消息动作 |
| [EmbedAgentMessage](../../frontend/src/components/embed/EmbedAgentMessage.vue) | Embed 目录 | 智能体消息复合组件：正文、思考/执行时间线、工具与交互卡、引用、产物、反馈、移动端操作 |
| [ChatScrollAnchors](../../frontend/src/components/chat/ChatScrollAnchors.vue) | 共享组件 | 到顶/到底滚动锚点 |
| [ChatRecoveryCard](../../frontend/src/components/chat/ChatRecoveryCard.vue) | 共享组件 | 后台运行恢复卡片（运行中/完成/失败等状态） |
| [ChatTodoCard](../../frontend/src/components/chat/ChatTodoCard.vue) | 共享组件 | 当前活跃执行计划的待办时间线 |
| [BashEnvBanner](../../frontend/src/components/chat/BashEnvBanner.vue)、[ScopeBoundBanner](../../frontend/src/components/chat/ScopeBoundBanner.vue)、[TeamLeadBanner](../../frontend/src/components/chat/TeamLeadBanner.vue)、[DatasetScopeBanner](../../frontend/src/components/chat/DatasetScopeBanner.vue) | 共享组件 | 沙箱环境、资源/范围/团队/数据集边界提示 |
| [SkillCreatedBanner](../../frontend/src/components/chat/SkillCreatedBanner.vue) | 共享组件 | 技能创建成功后的提示与后续动作 |

### 6.2 输入区

| 组件 | 路径 | 作用 |
|---|---|---|
| [ChatInput](../../frontend/src/components/embed/ChatInput.vue) | Embed 目录 | 主输入区：文本、附件、模型/思考配置、智能体切换、快捷指令栏、资源挂载、沙箱状态与操作、上下文压缩、反幻觉设置入口 |
| [AttachmentImageThumb](../../frontend/src/components/embed/AttachmentImageThumb.vue) | Embed 目录 | 图片附件缩略图（输入区与用户消息共用） |
| [SkillCascadeMenu](../../frontend/src/components/embed/SkillCascadeMenu.vue)、[McpCascadeMenu](../../frontend/src/components/embed/McpCascadeMenu.vue)、[ExpertCascadeMenu](../../frontend/src/components/embed/ExpertCascadeMenu.vue)、[DataKnowledgeCascadeMenu](../../frontend/src/components/embed/DataKnowledgeCascadeMenu.vue) | Embed 目录 | 输入区内的技能 / MCP / 专家 / 数据知识级联选择器 |
| [GeneratingWalker](../../frontend/src/components/embed/GeneratingWalker.vue) | Embed 目录 | 生成中的行走动画状态 |
| [InputPolishPanel](../../frontend/src/components/embed/InputPolishPanel.vue) | Embed 目录 | 输入润色面板 |
| [MentionList](../../frontend/src/components/agent/MentionList.vue) | 共享组件 | `@` 提及与工作区文件选择；内部使用 `WorkspaceFilePicker` |
| [ContextCompactionTimeline](../../frontend/src/components/chat/ContextCompactionTimeline.vue) | 共享组件 | 上下文压缩时间线 |
| [ConfirmModal](../../frontend/src/components/ConfirmModal.vue) | 共享组件 | 输入区的确认类弹窗（与壳层其他确认弹窗复用） |

输入区通过 `defineEmits` 回传配置、模型、智能体、资源、沙箱、快捷指令与系统命令等事件；壳层在模板中逐项接到发送、路由、资源、沙箱、交互等模块。**不要从 `ChatInput` 直接调用后端再改 `messages`**，否则会绕开壳层忙碌锁和身份/会话复位。

### 6.3 面板、抽屉与画布

| 组件 | 路径 | 作用 |
|---|---|---|
| [ResourceScopeModal](../../frontend/src/components/embed/ResourceScopeModal.vue) | Embed 目录 | 会话资源范围选择弹窗 |
| [ChatCanvas](../../frontend/src/components/embed/ChatCanvas.vue) | Embed 目录 | 画布：工作区文件/生成文件预览，内部组合 Markdown、文档、表格与保存对话框 |
| [CanvasMarkdownRenderer](../../frontend/src/components/embed/CanvasMarkdownRenderer.vue)、[CanvasReaderShell](../../frontend/src/components/embed/CanvasReaderShell.vue)、[DocumentViewer](../../frontend/src/components/embed/DocumentViewer.vue)、[PivotTable](../../frontend/src/components/embed/PivotTable.vue) | Embed 目录 | 画布 Markdown、阅读器外壳、文档/表格展示 |
| [WorkspaceDirectorySaveDialog](../../frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue) | Embed 目录 | 画布/工作区保存位置选择 |
| [WorkspaceActionMenu](../../frontend/src/components/embed/WorkspaceActionMenu.vue)、[WorkspaceFilePicker](../../frontend/src/components/embed/WorkspaceFilePicker.vue) | Embed 目录 | 工作区文件动作菜单；提及栏中的工作区文件选择器 |
| [BrowserPanel](../../frontend/src/components/embed/BrowserPanel.vue) | Embed 目录 | 服务端浏览器实时画面与控制；消费 `useEmbedBrowserPanel` 状态 |
| [WebPreviewPanel](../../frontend/src/components/embed/WebPreviewPanel.vue) | Embed 目录 | 网页预览面板 |
| [CitationPopover](../../frontend/src/components/CitationPopover.vue) | 共享组件 | 引用浮层 |
| [RagPreviewDrawer](../../frontend/src/components/RagPreviewDrawer.vue) | 共享组件 | RAG 原文/文档预览抽屉；内部可复用 `DocumentViewer` |
| [ToolOutputDrawer](../../frontend/src/components/chat/ToolOutputDrawer.vue) | 共享组件 | 工具完整输出抽屉，纯 JSON 可格式化展示 |
| [TraceLogViewer](../../frontend/src/components/TraceLogViewer.vue) | 共享组件 | 执行链路日志查看器 |
| [EmbedTraceModal](../../frontend/src/components/embed/EmbedTraceModal.vue) | Embed 目录 | Embed 独立的完整执行链路弹窗 |
| [KnowledgePortalDrawer](../../frontend/src/components/knowledge/KnowledgePortalDrawer.vue) | 共享组件 | 知识门户抽屉 |
| [DatasetPortalDrawer](../../frontend/src/components/chatbi/DatasetPortalDrawer.vue) | 共享组件 | 数据门户/数据集抽屉 |
| [WorkspaceBrowserDrawer](../../frontend/src/components/embed/WorkspaceBrowserDrawer.vue) | Embed 目录 | 工作区文件浏览器 |
| [MyArtifactsDrawer](../../frontend/src/components/embed/MyArtifactsDrawer.vue) | Embed 目录 | 我的产物/可复用结果抽屉；内部使用 `ReusableResultList` |
| [MemoryBrowserDrawer](../../frontend/src/components/embed/MemoryBrowserDrawer.vue) | Embed 目录 | 记忆浏览器/挂载选择 |
| [PersonalResourcesModal](../../frontend/src/components/embed/PersonalResourcesModal.vue) | Embed 目录 | 个人资源弹窗；内部使用 `PersonalResourcePanelLoader` |
| [ChatModelCallStatsModal](../../frontend/src/components/chat/ChatModelCallStatsModal.vue) | 共享组件 | 模型调用/Token 统计弹窗 |
| [MySandboxesModal](../../frontend/src/components/chat/MySandboxesModal.vue)、[DockerTerminalModal](../../frontend/src/components/chat/DockerTerminalModal.vue)、[K8sTerminalModal](../../frontend/src/components/chat/K8sTerminalModal.vue) | 共享组件 | 我的沙箱列表/清理、Docker 终端、Kubernetes 沙箱终端 |

### 6.4 弹窗、浮层与通知

| 组件 | 路径 | 作用 |
|---|---|---|
| [EmbedStateOverlays](../../frontend/src/components/embed/EmbedStateOverlays.vue) | Embed 目录 | 等待宿主 `INIT_CONFIG` 的骨架遮罩、无权限/认证失败遮罩等页面级状态 |
| [ChatSettings](../../frontend/src/components/embed/ChatSettings.vue) | Embed 目录 | 对话设置：主题、Markdown 主题、思考密度、边框/头像、反幻觉等 |
| [ChatTour](../../frontend/src/components/embed/ChatTour.vue) | Embed 目录 | 功能引导弹层，数据来自 `useEmbedTour` / `tourSteps.ts` |
| [EmbedHelpGuideModal](../../frontend/src/components/embed/EmbedHelpGuideModal.vue) | Embed 目录 | 帮助指南 |
| [EmbedCommandModal](../../frontend/src/components/embed/EmbedCommandModal.vue) | Embed 目录 | 快捷指令管理（新增/编辑/删除） |
| [DataPortalReportCreateModal](../../frontend/src/components/data-portal/DataPortalReportCreateModal.vue) | 共享组件 | 数据门户报表创建 |
| [SavedReportRunModal](../../frontend/src/components/chat/SavedReportRunModal.vue) | 共享组件 | 固化报表运行参数与确认 |
| [ChatBIMonitorDialog](../../frontend/src/components/chatbi/ChatBIMonitorDialog.vue) | 共享组件 | ChatBI 监控/数据对话框 |
| [PortalNotificationBell](../../frontend/src/components/PortalNotificationBell.vue) | 共享组件 | Embed 内独立站内消息弹层，不依赖 Dashboard 顶栏 |
| [ConfirmModal](../../frontend/src/components/ConfirmModal.vue) | 共享组件 | 删除、停止、二次确认等 |

### 6.5 其他 Embed 目录组件

| 组件 | 作用 |
|---|---|
| [ReusableResultList](../../frontend/src/components/embed/ReusableResultList.vue) | 可复用结果列表，供产物抽屉使用 |
| [PersonalResourcePanelLoader](../../frontend/src/components/embed/PersonalResourcePanelLoader.vue) | 个人资源面板加载器，供个人资源弹窗使用 |
| [ExpertCapsule.vue](../../frontend/src/components/embed/ExpertCapsule.vue) | 历史实验组件，当前未被代码引用 |
| [MessageArtifactsDrawer.vue](../../frontend/src/components/embed/MessageArtifactsDrawer.vue) | 历史实验组件，当前未被代码引用 |

### 6.6 非 embed 目录的共享组件

| 组件 | 路径 | 在 EmbedChat 中的用途 |
|---|---|---|
| ChatHistorySidebar | [components/ChatHistorySidebar.vue](../../frontend/src/components/ChatHistorySidebar.vue) | 会话历史 |
| ShareConversationDialog | [components/ShareConversationDialog.vue](../../frontend/src/components/ShareConversationDialog.vue) | 会话分享 |
| ChatExecutionTimeline | [components/chat/ChatExecutionTimeline.vue](../../frontend/src/components/chat/ChatExecutionTimeline.vue) | 智能体消息内执行时间线 |
| MessageRenderer | [components/MessageRenderer.vue](../../frontend/src/components/MessageRenderer.vue) | Markdown / 正文渲染 |
| ChatScrollAnchors | [components/chat/ChatScrollAnchors.vue](../../frontend/src/components/chat/ChatScrollAnchors.vue) | 滚动锚点 |
| ChatRecoveryCard / ChatTodoCard | [components/chat/ChatRecoveryCard.vue](../../frontend/src/components/chat/ChatRecoveryCard.vue)、[components/chat/ChatTodoCard.vue](../../frontend/src/components/chat/ChatTodoCard.vue) | 恢复卡片 / 待办计划 |
| ActiveRunsPopover | [components/chat/ActiveRunsPopover.vue](../../frontend/src/components/chat/ActiveRunsPopover.vue) | 进行中任务 |
| ToolOutputDrawer / TraceLogViewer | [components/chat/ToolOutputDrawer.vue](../../frontend/src/components/chat/ToolOutputDrawer.vue)、[components/TraceLogViewer.vue](../../frontend/src/components/TraceLogViewer.vue) | 工具完整输出 / 执行链路 |
| CitationPopover / RagPreviewDrawer | [components/CitationPopover.vue](../../frontend/src/components/CitationPopover.vue)、[components/RagPreviewDrawer.vue](../../frontend/src/components/RagPreviewDrawer.vue) | 引用与 RAG 预览 |
| KnowledgePortalDrawer / DatasetPortalDrawer | [components/knowledge/KnowledgePortalDrawer.vue](../../frontend/src/components/knowledge/KnowledgePortalDrawer.vue)、[components/chatbi/DatasetPortalDrawer.vue](../../frontend/src/components/chatbi/DatasetPortalDrawer.vue) | 知识门户 / 数据门户 |

完整的共享组件引用可在 `EmbedChat.vue` 的 import 区和模板中检索；共享组件同时服务平台其他页面，改变其 props/emits 时要同步检查调用方。

### 6.7 `EmbedAgentMessage` 的子组件

`EmbedAgentMessage` 自身不再直接承担所有渲染，而是聚合以下共享组件：

| 类别 | 组件 |
|---|---|
| 正文与时间线 | `MessageRenderer`、`ChatExecutionTimeline`、`ImageGenerationPlaceholder`、`ErrorDetailCard` |
| 权限与确认 | `ToolPermissionCard`、`GroundingBlockedCard`、`BusinessConfirmationCard`、`UserQuestionCard`、`UserQuestionBodyBlock` |
| ChatBI | `DatasetCapabilityMenu`、`ChatBIInsightPanel`、`ChatBIContinueAnalysis`、`ChatBIMetadataGuide` |
| 结果与动作 | `AgentHandoffNotice`、`ReusableResultNotice`、`MessageActionMenus`、`MessageContinueAnalysis`、`MobileActionSheet`、`MobileMessageActionsSheet` |

这些子组件分别位于 [components/chat](../../frontend/src/components/chat)、[components/chatbi](../../frontend/src/components/chatbi)、[components](../../frontend/src/components) 下；具体 props/emits 以各组件定义为准。消息层只负责把动作向外抛，权限/确认/提问卡的真正状态机在交互动作 composable 和壳层。

## 7. 子组件接口速查

### 7.1 `EmbedAgentMessage`

**主要 props（按用途分组）**：

- 消息与上下文：`msg`、`messages`、`isLastAgentMessage`、`isRegenerateTarget`、`isProcessing`、`showStalledPrompt`、`conversationId`、`isGeneralAgent`、`quickContext`。
- 显示偏好：`hideChatAvatar`、`hideMessageBorder`、`hideEmbedLikeDislike`、`markdownTheme`、`expandThoughts`、`reasoningDensity`、`avatarSrc`。
- 数据/产物金额与数量：`hasConversationDataFile`、`hasConversationReusableResult`、`hasConversationArtifact`、`conversationReusableResultCount`、`conversationArtifactCount`、`reusableCount`、`artifactCount`。
- 移动端动作层：`mobileActionsOpen`、`mobileActionsFocus`。

`reusableCount` / `artifactCount` 是**本条消息**的计数，`conversationReusableResultCount` / `conversationArtifactCount` 是**当前会话**的汇总；两者分别驱动消息徽标和会话统计入口，改入口时不要混用。

**emits（按用途分组）**：

- 基础动作：`open-settings`、`avatar-error`、`stop-generation`、`regenerate`、`feedback`、`copy-message`、`quick-question`。
- 工具与权限：`view-tool-output`、`confirm-permission`、`revoke-permission`、`discard-permission`、`expire-permission`、`submit-external-execution`、`grounding-action`。
- 交互卡：`submit-business-confirmation`、`submit-user-question`、`user-question-option-action`。
- 数据/引用/画布/产物：`record-dataset-question-click`、`clear-dataset-question-click`、`refresh-dataset-menu`、`execute-saved-report`、`show-citation`、`open-citation-popover`、`open-canvas`、`preview-generated-file`、`open-browser-url`、`open-reusable-results`、`open-artifacts`、`open-stats`、`open-trace`、`save-report`、`export-data`。
- ChatBI：`chatbi-continue-select`、`chatbi-result-action`、`sheet-chatbi-action`。
- 移动端操作层：`open-mobile-actions`、`close-mobile-actions`。

典型父级接线（在 `EmbedChat.vue` 模板中）：

| 子组件事件 | 页面承接 |
|---|---|
| `view-tool-output` | `openToolOutputDrawer(msg, $event)` |
| `confirm-permission` | `confirmPendingPermission(msg, confirmed, scope)` |
| `open-canvas` | `handleOpenCanvas` |
| `execute-saved-report` | `handleExecuteSavedReport` |
| `submit-business-confirmation` | `submitBusinessConfirmation(msg, payload)` |
| `submit-user-question` | `submitUserQuestion(msg, payload)` |
| `regenerate` | `regenerate` |

### 7.2 `ChatInput`

输入区的事件面较宽，按类别理解即可：

- 双向绑定与配置：`update:modelValue`、`update:approvalMode`、`update:selectedModel`、`update:thinking-enable-override`、`update:reasoning-effort-override`、`update:temperature-override`、`update:image-size`。
- 发送与指令：`send`、`stop`、`system-command`、`toggle-shortcuts`、`open-command-manager`。
- 智能体与模型：`switch-mode`、`switch-to-auto`、`switch-to-expert`、`manage-model-issue`、`refresh-agents`、`refresh-models`。
- 快捷指令管理：`upload-image`、`edit-command`、`delete-command`、`drag-start`、`drop-cmd`、`reorder-commands`。
- 资源：`select-knowledge-base`、`select-local-fs`、`select-memory`、`select-mcp-tool`、`ignore-ltm`、`dismiss-ltm`。
- 沙箱、上下文压缩与反幻觉：`refresh-context-compactions`、`manual-context-compaction`、`start-sandbox-workspace`、`refresh-sandbox-workspace`、`stop-sandbox-workspace`、`restart-sandbox-workspace`、`keep-sandbox-alive`、`open-my-sandboxes`、`refresh-my-sandboxes`、`open-docker-terminal`、`sandbox-health-report`、`disable-grounding`、`open-grounding-settings`、`dismiss-sandbox-warm-hint`。

页面层的核心接线包括：`@send="sendMessage"`、`@stop="stopGeneration"`、`@switch-mode="handleSwitchMode"`、`@system-command="handleSystemCommand"`、`@update:selected-model="handleEmbedModelSelection"`。修改输入区事件时，优先沿用现有事件再在壳层扩展，而不是在输入组件内直接发请求。

### 7.3 `EmbedChatHeader`

主要事件分为：

- 顶栏 UI：`header-tap`、`toggle-history-sidebar`、`header-shortcuts-click`、`dismiss-shortcuts-hint`、`open-settings`、`toggle-browser-panel`、`toggle-full-screen`、`open-help`、`open-account`、`switch-to-auto`。
- 进行中运行：`toggle-active-runs`、`close-active-runs`、`open-active-runs`、`active-run-select`、`active-run-terminate`、`active-run-refresh`、`active-runs-open-history`。
- 旧 token 提示：`dismiss-legacy-token-hint`、`ignore-legacy-token-hint`。

顶栏只负责入口和展示，打开的抽屉、设置、帮助、浏览器和切换动作由壳层处理。

### 7.4 `ChatHistorySidebar`

壳层向它传入历史列表、加载状态、当前会话、运行中/过期会话集合、筛选器、可选智能体与置顶/分享等信息；它回传以下事件：

`update:filters`、`reset-filters`、`fetch-history`、`load-more`、`load-chat`、`open-full-logs`、`delete-history`、`delete-group`、`new-chat`、`export-chat`、`toggle-pin`、`share-chat`、`toast`。

这些事件分别接到 `useEmbedHistory`、壳层的会话采用/收尾逻辑、分享弹窗和 Trace 入口。`ChatHistorySidebar` 同时服务平台其他页面，不能把 Embed 专属状态硬编码进该组件。

## 8. 类型、工具与样式

### 8.1 类型

- [types/embedChat.ts](../../frontend/src/types/embedChat.ts)：
  - 消息与日志：`Message`、`LogEntry`、`ChatFile`、`ChatSendSnapshot`、`ChatSendOverrides`、`EmbedNoticeView`。
  - 快捷与交互：`QuickQuestionContext`、`QuickQuestionPayload`、`PermissionNotice`、`SkillMeta`、`SavedReportPayload`、`UrlAgentAccessErrorView`。
  - 数据集与导航：`DatasetCapabilityQuestion`、`DatasetNavigationPayload`。
  - 这些类型同时被 `EmbedChat.vue`、`EmbedAgentMessage.vue` 与发送/恢复/面板 composable 使用，新增字段时应检查历史消息兼容性和快照序列化。
- [types/markdownTheme.ts](../../frontend/src/types/markdownTheme.ts)：`MARKDOWN_THEMES` 与 `MarkdownTheme`，当前 9 套：`default`、`minimal`、`academic`、`apple`、`warm`、`compact`、`bauhaus`、`editorial`、`zen`。

### 8.2 关键工具模块

| 类别 | 模块 | 用途 |
|---|---|---|
| Markdown / 消息辅助 | [messageHelpers.ts](../../frontend/src/utils/embed/messageHelpers.ts) | 嵌入消息的角色判断、时间展示、token 统计、技能徽标、用户提问正文拆分、可见正文等 |
| 图表 | [chartLocalPatch.ts](../../frontend/src/utils/embed/chartLocalPatch.ts) | 图表本地 option 补丁 |
| 小程序宿主 | [miniprogramHost.ts](../../frontend/src/utils/embed/miniprogramHost.ts) | 小程序 WebView 宿主适配 |
| SSE | [agentscopeSseHandlers.ts](../../frontend/src/utils/agentscopeSseHandlers.ts) | AgentScope 流事件解析/分派、日志构建、时间线叙事、权限/外部执行事件；EmbedChat 与 AgentDebug 共用 |
| 流式快照 | [embedStreamSnapshot.ts](../../frontend/src/utils/embedStreamSnapshot.ts) | 快照构建、可恢复性判断、序列化、流错误后缀清理 |
| 续显规划 | [conversationStreamReplay.ts](../../frontend/src/utils/conversationStreamReplay.ts) | 事件合并、恢复前草稿复位、续显计划 |
| 运行恢复 | [runRecoverySync.ts](../../frontend/src/utils/runRecoverySync.ts)、[recoveryCard.ts](../../frontend/src/utils/recoveryCard.ts)、[runStatusConvergence.ts](../../frontend/src/utils/runStatusConvergence.ts) | 历史同步规划、恢复卡状态机、run-status 收敛 |
| 流稳定性 | [streamLiveness.ts](../../frontend/src/utils/streamLiveness.ts)、[streamErrorPresentation.ts](../../frontend/src/utils/streamErrorPresentation.ts)、[streamContentSanitize.ts](../../frontend/src/utils/streamContentSanitize.ts) | 无响应判定、错误呈现、内部上下文块清理 |
| 时间线与交互状态 | [processTimeline.ts](../../frontend/src/utils/processTimeline.ts)、[businessConfirmation.ts](../../frontend/src/utils/businessConfirmation.ts)、[userQuestion.ts](../../frontend/src/utils/userQuestion.ts) | 历史时间线回填、业务确认/用户提问状态解析 |
| 历史与会话 | [conversationHistoryRequest.ts](../../frontend/src/utils/conversationHistoryRequest.ts)、[conversationFinalize.ts](../../frontend/src/utils/conversationFinalize.ts)、[conversationId.ts](../../frontend/src/utils/conversationId.ts) | 首屏历史是否启动、会话收尾、会话 ID 生成 |
| 认证与宿主 | [authRecovery.ts](../../frontend/src/utils/authRecovery.ts)、[authSessionEvents.ts](../../frontend/src/utils/authSessionEvents.ts)、[embedHostTrust.ts](../../frontend/src/utils/embedHostTrust.ts)、[embedConfigSource.ts](../../frontend/src/utils/embedConfigSource.ts) | 认证恢复控制器、登录失效/恢复事件、PostMessage 来源信任、配置来源判定 |
| UI 辅助 | [embedFirstScreen.ts](../../frontend/src/utils/embedFirstScreen.ts)、[pinnedDrawerLayout.ts](../../frontend/src/utils/pinnedDrawerLayout.ts)、[generatedFileUrl.ts](../../frontend/src/utils/generatedFileUrl.ts)、[embedThoughtStages.ts](../../frontend/src/utils/embedThoughtStages.ts)、[imageGenerationPlaceholder.ts](../../frontend/src/utils/imageGenerationPlaceholder.ts)、[skillCreated.ts](../../frontend/src/utils/skillCreated.ts)、[agentAvatar.ts](../../frontend/src/utils/agentAvatar.ts)、[toolLogDisplay.ts](../../frontend/src/utils/toolLogDisplay.ts)、[markdownTypographer.ts](../../frontend/src/utils/markdownTypographer.ts) | 首屏骨架、钉住抽屉布局、生成文件链接、思考阶段聚合、出图占位、技能提示门控、头像解析、工具日志展示、Markdown 排版保护 |

### 8.3 样式与主题

- [styles/embedChatMarkdown.css](../../frontend/src/styles/embedChatMarkdown.css) 同时被以下两个组件以 scoped 方式引入：
  - [EmbedChat.vue](../../frontend/src/views/EmbedChat.vue)（欢迎/壳层仍用到的 Markdown 样式）；
  - [EmbedAgentMessage.vue](../../frontend/src/components/embed/EmbedAgentMessage.vue)（消息正文）。
- 由于是 scoped 引入，两个组件各自编译一份；改主题变量、表格滚动、引用样式时要同时检查这两条渲染路径。
- `.dark` 类在页面根节点（`EmbedChat.vue`），消息子组件内的深色覆盖需按现有 `:deep` / `[class*="markdown-theme-"]` 选择器约定写，不能假定每个消息节点自己带 `.dark`。
- [ChatSettings](../../frontend/src/components/embed/ChatSettings.vue) 提供主题选择；`markdownTheme` 在 `EmbedChat.vue`、`EmbedAgentMessage.vue`、`useEmbedRoutingAndAgents.ts` 的 `EmbedRoutingConfig` 中使用共享 `MarkdownTheme` 类型，不再各自写旧版 6 主题联合类型。
- 主题选择存在多个需要同步的落点：共享枚举、`ChatSettings` 的选项、启动时的本地配置白名单、账号偏好 `prefs.markdown_theme` 恢复，以及 CSS 的 `.markdown-theme-*` 定义。新增/删除主题时不要只改其中一处。
- `EmbedChat.vue` 的全局 `<style>` 仍提供 `animate-pulse-fast`、`animate-bounce-dot` 等动画类，消息子组件依赖它们；主壳的 scoped CSS 里也还有骨架/过渡动画。继续拆组件时，如果某段样式只服务子组件，要一并迁移并确认全局动画仍可达。

## 9. 测试与回归

### 9.1 关键契约文件

| 文件 | 守护内容 |
|---|---|
| [test_embed_refactor_hardening_contract.py](../../tests/frontend/test_embed_refactor_hardening_contract.py) | 重构 review 修复的集中防线：认证、流恢复、身份/模型/工作区/沙箱复位、事件转发等；基线时 46 个用例 |
| [test_conversation_scoped_state_registry_contract.py](../../tests/frontend/test_conversation_scoped_state_registry_contract.py) | `@conversation-scoped` 注册与统一复位、复位顺序、入口唯一性 |
| [test_embed_cross_user_session_isolation_contract.py](../../tests/frontend/test_embed_cross_user_session_isolation_contract.py) | 跨用户会话隔离 |
| [test_embed_replay_single_writer_contract.py](../../tests/frontend/test_embed_replay_single_writer_contract.py) | 续显/恢复期间的单写者与流归属 |
| [test_embed_run_recovery_contract.py](../../tests/frontend/test_embed_run_recovery_contract.py) | 刷新/切页后的运行恢复 |
| [test_chat_surface_refactor_contract.py](../../tests/frontend/test_chat_surface_refactor_contract.py) | 聊天 surfaces 拆分相关结构与职责边界 |
| [test_embed_auth_failure_message_contract.py](../../tests/frontend/test_embed_auth_failure_message_contract.py) | 认证失败原因与文案映射 |
| [test_embed_awaiting_init_contract.py](../../tests/frontend/test_embed_awaiting_init_contract.py) | 等待宿主 `INIT_CONFIG` 的状态 |
| [test_embed_session_token_exchange_contract.py](../../tests/frontend/test_embed_session_token_exchange_contract.py) | 嵌入会话令牌兑换 |
| [test_embed_history_sidebar_bootstrap_contract.py](../../tests/frontend/test_embed_history_sidebar_bootstrap_contract.py) | 历史侧栏首屏引导加载 |

更多用例用 `ls tests/frontend/test_embed*_contract.py`、`ls tests/frontend/test_chat*contract.py` 查找。与宿主来源信任、自动滚动、主题同步、首屏骨架等相关的 Node 行为测试在 [tests/frontend](../../tests/frontend) 下，常见后缀为 `.mjs`。

大量前端契约是**直接读取源码文本**，断言文件位置、函数顺序、事件转发和复位顺序。这是有意为之：这类测试能低成本拦住“改了一个文件忘改另一个”。因此移动代码、改事件名或改复位顺序时，要同步判断是否修改测试意图，而不是机械删断言。

### 9.2 建议验证命令

```bash
# 与 Embed 重构/身份/恢复直接相关的契约
pytest --confcutdir=tests/frontend -q \
  tests/frontend/test_embed_refactor_hardening_contract.py \
  tests/frontend/test_conversation_scoped_state_registry_contract.py \
  tests/frontend/test_embed_cross_user_session_isolation_contract.py \
  tests/frontend/test_embed_replay_single_writer_contract.py \
  tests/frontend/test_embed_run_recovery_contract.py

# 类型检查（不要使用 pnpm exec vue-tsc）
cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b

# 模板结构编译
node tests/frontend/compile_vue_templates.cjs

# 空白/冲突标记检查
git diff --check
```

按改动范围选择相关契约即可，不要每次改文档或小修复都跑全量。纯文档改动通常只需检查链接、代码块围栏和 `git diff --check`。

## 10. 修改与维护清单

修改 EmbedChat 时建议按下面顺序确认：

1. **状态归属**：这是壳层共享状态、某个 composable 的领域状态，还是组件局部状态？不要为了少写 props 把跨模块状态塞进子组件。
2. **会话级登记**：新状态是否随会话切换/新建/丢弃而失效？是则在声明处标 `// @conversation-scoped: <name>`，并加入 `resetConversationScopedState()`。
3. **身份级复位**：状态是否依赖用户或可能保存用户内容？是则加入 `resetSessionForIdentityChange` 的对应清理，必要时新增专用 reset 函数并接入。
4. **在途请求作废**：新增异步请求要带请求序号/代次；换身份、切会话、智能体变化时按现有 `*Seq` 方式作废，写入前检查归属。
5. **流归属**：新增 SSE 事件或恢复逻辑要遵循 `liveWriterToken` / generation / 游标规则；不能从历史或组件直接覆盖活流消息。
6. **事件转发**：子组件只 emits，页面壳显式转发到 composable；新增事件应同时补父子接线、相关契约和 `tests/CHECKLIST.md`。
7. **面板/资源生命周期**：新面板在打开前加载所需数据，关闭可保留 UI，但换身份必须关闭并清空；需要会话级加载的抽屉按当前会话重新拉取。
8. **样式落点**：改 Markdown 看 `embedChatMarkdown.css` 的两个引入点；改动画看全局 `<style>` 是否被子组件依赖。
9. **文档同步**：新增/删除 composable、组件、宿主事件、系统命令或复位入口时，更新本文对应表格和常见入口。

## 11. 已知边界与后续清理

- **主壳仍然很重**：`EmbedChat.vue` 仍是唯一路由页面，`onMounted`、`initChat`、历史首屏、会话切换、`resetSessionForIdentityChange`、布局和大量事件接线仍在壳层。“拆出 17 个 composable”不等于“壳已经变薄”；改这些核心链路不能只改一个模块。
- **并发安全靠代次/锁/复位约定维持**：新增异步链路若忘记作废或登记，契约测试能拦住一部分明确标记的状态，但拦不住所有隐式闭包。评审时优先看“旧响应会不会晚到写状态”。
- **chunk 顺序和回调闭包有耦合**：各 composable 在壳层一次创建，通过 options 接收函数和 ref；部分 watcher/回调依赖初始化顺序。调整 `useEmbed*` 的创建顺序或把回调改成延迟解析前，需验证唤醒、resume、宿主消息和参数恢复。
- **Markdown CSS 的 scoped 双引入**：当前在两个组件里重复引入同一份共享 CSS（各自编译），且 `.dark` 在根节点；后续若继续拆消息子组件，要统一评估是否改为全局样式或 CSS 变量注入。
- **主壳遗留样式与全局动画**：`animate-pulse-fast`、`animate-bounce-dot` 等仍在 `EmbedChat.vue` 的全局 `<style>` 中，消息组件直接使用。继续拆组件时注意不要把这些类一起删掉。
- **未被引用的历史组件**：`ExpertCapsule.vue`、`MessageArtifactsDrawer.vue` 当前没有调用方，保留不代表仍然生效；删除前先确认没有外部脚本或分支依赖。
- **旧设计文档会误导**：[embed-web.md](./embed-web.md) 是早期草案，参数与当前实现不一致；当前实现以本文和代码为准，对外集成以 [embed_integration_guide.md](../../docs/md/embed_integration_guide.md) 为准。
- **测试与实现同步成本**：大量源码级契约让结构变更必须同步更新测试；这是保护机制，不要把它当成“测试写死了实现细节”就批量删除。

## 12. 参考资料与代码阅读路线

### 12.1 建议阅读顺序

1. 从 [EmbedChat.vue](../../frontend/src/views/EmbedChat.vue) 的模板看页面分区和直接子组件，再看 `<script setup>` 的 import 与核心状态。
2. 读 `onMounted`、`initChat`，再读 [useEmbedAuth.ts](../../frontend/src/composables/embed/useEmbedAuth.ts)，理解“凭据 → 身份 → 会话 → 首屏”的顺序。
3. 读 [useEmbedSendMessage.ts](../../frontend/src/composables/embed/useEmbedSendMessage.ts)、[useEmbedStreamRecovery.ts](../../frontend/src/composables/embed/useEmbedStreamRecovery.ts)、[agentscopeSseHandlers.ts](../../frontend/src/utils/agentscopeSseHandlers.ts)，理解发送与恢复。
4. 读 [EmbedAgentMessage.vue](../../frontend/src/components/embed/EmbedAgentMessage.vue) 和 [ChatInput.vue](../../frontend/src/components/embed/ChatInput.vue)，顺着 emits 回到壳层。
5. 最后读 `resetConversationScopedState`、`resetSessionForIdentityChange` 及相关契约，理解“为什么这些状态不能漏清”。
6. 历史修改背景见 [tests/CHECKLIST.md](../../tests/CHECKLIST.md)；相邻设计见 [CHAT_FLOW.md](./chat/CHAT_FLOW.md)、[AGENTSCOPE_RUNTIME.md](./AGENTSCOPE_RUNTIME.md)、[AGENT_ROUTING_DESIGN.md](./AGENT_ROUTING_DESIGN.md)。

### 12.2 相关文档

- [嵌入式组件集成指南](../../docs/md/embed_integration_guide.md)：对外 Ticket / PostMessage / 主题 / SDK 示例。
- [API 集成指南](../../docs/md/api_integration_guide.md)：平台 API / 嵌入集成概览。
- [聊天端到端流程](./chat/CHAT_FLOW.md)。
- [AgentScope 运行时](./AGENTSCOPE_RUNTIME.md)。
- [智能体路由设计](./AGENT_ROUTING_DESIGN.md)。
- [早期 Embed 设计草案](./embed-web.md)。

> 本文按代码基线 `45334984`、`a96c491f` 整理。后续新增或删除 composable、组件、宿主事件、系统命令、复位入口时，请同步更新本文。
