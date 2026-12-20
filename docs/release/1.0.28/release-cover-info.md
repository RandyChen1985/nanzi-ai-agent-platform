# NanZi AI Agent Platform v1.0.28.0 Cover Info

## 封面主标题

NanZi AI Agent Platform v1.0.28.0

## 封面副标题

聊天框语音输入全链路 · 系统配置与上下文可视化重做 · 工具结果由框架卸载 · 达梦 DM 数据源 · 元数据巡检差异忽略 · 工作空间安全加固

## 🎯 120 字核心引流文案（带钩子）

### 版本一：痛点反转版（推荐·公众号导读/朋友圈）
> 这一版解决的是三件「憋了很久」的事：想说话不想打字，输入框里却始终只有一个键盘；参数、模型、品牌个性化三个页面越做越满，找一项配置要滚半天、改完不知道变成了什么；工具返回一长段内容就被硬截断在 64Ki，模型根本没机会读全。NanZi v1.0.28.0 把语音输入连模型协议自动适配一起打通，把参数配置、上下文管理、模型管理与品牌个性化重做了一遍，把超长工具结果交给 AgentScope 按 token 卸载到工作区文件；还带来达梦 DM 数据源、巡检差异忽略规则与工作空间安全加固。

### 版本二：极客硬核版（技术社区/群发）
> NanZi v1.0.28.0 三条主线：①语音输入——模型管理新增 `stt` 类型与默认语音模型 `stt_model_name`，`MediaRecorder` 的 webm 在浏览器转 16kHz 单声道 WAV（上游网关缺 EBML 解析器会直接 500），百炼 / 火山按供应商静默走 Chat Completions + `input_audio`、Kimi / DeepSeek 直接拦截，取消与并发靠代次 token 隔离；②配置体验——参数页 `⌘K` 命令面板 + 跨组聚合 + 沙箱 5 宫格卡片，上下文管理 11 项参数可视化弹层（痛点反查 / 4 幕演练 / 一键定位），模型管理双视图 + 672px 宽抽屉 + 诊断悬浮通知 + 关系抽屉白名单与引用计数，品牌个性化四场景实时预览；③工具结果卸载——去掉平台 64Ki 硬截断，新增 `tool_result_hard_max_chars`（默认 1,000,000 字符，200~10,000,000）与 `agentscope_tool_result_limit`（默认 65536 token），超限落盘并提示词引导先 Read 回读。另有达梦 DM 全链路（`dmPython`、ROWNUM 分页与计数、用户同步与画像）、元数据巡检差异忽略（忽略持续存在期间生效、差异消失自动失效 status 3 / 待处理自动关闭 status 4、删除类不可忽略）、工作空间全链路安全加固，以及文件分享 `/site-t/{token}/` 路径段令牌与 MCP 组合密钥全掩码脱敏。

### 版本三：企业安全与协同版（企业集成与管理）
> 对要落到生产环境的使用，本版的增量集中在「边界可证」与「配置可控」：工作空间把软链、被禁技能路径、`.versions` 绕过、回收站保留文件、解压高危扩展名、团队目录写授权（行锁内复验）与 AI 写团队空间校验全部收紧，`/serve` 边界收敛到票据真实根并复检 fd；模型白名单修复 `scope=chat` 取错用户字段导致的全站白名单并集（既有 Critical），计数仅管理员或 `element:system:config_save` 可读；MCP 动态请求头补齐角色 / 作用域守卫，组合密钥命中后整串替换为 `***` 不再露首尾；LDAP 目录分页截断精确判定并透出到同步日志与前端；管理员脚本按目录固定数据库类型，PG 脚本不再误连 MySQL；Redis 8 成为默认镜像，健康检查与实例标识同时兼容 Redis Stack。

## 视觉关键词

- 语音转文字（Voice to Text）
- 命令面板与参数可视化（Command Palette & Config Guide）
- 模型关系图谱（Model Reference Graph）
- 框架卸载与落盘回读（Tool Result Offload）
- 国产数据库达梦（Dameng DM）
- 忽略与对账（Ignore & Reconcile）
- 安全边界闭环（Hardened Boundaries）

## 推荐用途

- GitHub Release 头图
- 微信公众号文章封面 / 焦点首图
- 技术社区（掘金、知乎、V2EX、开源中国）发版文章配图
- 官方发布宣传横幅

## 生成图路径

`docs/release/1.0.28/release-cover-v1.0.28.0.png`

## 最终生图提示词

```text
Use case: ads-marketing
Asset type: 16:9 release-note cover image, final project asset
Primary request: Create an ultra-modern, cinematic enterprise tech cover image for "NanZi AI Agent Platform v1.0.28.0" release notes. This release adds full-chain voice input in chat, redesigns system configuration and context visualization, offloads oversized tool results to workspace files, adds Dameng DM data-source support, introduces metadata schema drift ignore rules, and hardens workspace security boundaries.
Canvas: 16:9 landscape, 2048x1152 resolution.
Scene/backdrop: A futuristic command-and-configuration deck floating above a deep slate navy void threaded with slow cyan data streams, built from brushed dark metal and frosted glass. The mood is calm engineering rigor and trustworthy control. In the focal center: a sleek chat input bar with a glowing microphone capsule on the left, emitting a flowing cyan waveform that resolves into crisp text glyphs, symbolizing voice input. To the upper left: a floating command palette panel with a subtle search bar and a stack of config cards, one of them spotlighted and linked by a thin luminous line to a small live preview pane, symbolizing the command palette and parameter visualization. To the right: a tidy grid of model cards with an illuminated node-link reference graph connecting role and user badges to a central model node, symbolizing model reference relationships. In the lower center: a tall translucent tool-output stream where one oversized block breaks into a folded paper ribbon being tucked into a neat labeled workspace file, with a small magnifier reading it back, symbolizing framework offload and read-back. In the lower right: a compact hexagonal database glyph with a subtle "DM" monogram seated beside a set of drifting schema nodes, one node wearing a dimmed "ignored" seal and another clicking into a cleared check, symbolizing Dameng data source and drift ignore/reconcile. In the background corners: a thin illuminated shield mesh with a few red intrusion lines deflecting off its surface, symbolizing hardened security boundaries.
Subject: Full-chain voice input with provider protocol auto-adaptation, redesigned system configuration and context visualization, model registry dual views and whitelist references, tool result offload with read-back guidance, Dameng DM data source support, metadata drift ignore and reconciliation, workspace security hardening.
Style/medium: State-of-the-art 3D digital tech render, ultra-crisp studio lighting, cinematic depth of field, balanced volumetric illumination, clean minimal enterprise UI accents, subtle glassmorphism.
Composition/framing: Balanced wide-angle landscape composition with an inspiring center of gravity, generous breathing room on the top-left for typography overlay, strictly clean and uncluttered.
Lighting/mood: Calm, trustworthy, engineering rigor; sapphire blue (#2563eb), electric cyan (#06b6d4), modern slate navy (#0f172a / #1e293b), emerald mint (#10b981) for verified state and reconciled checks, restrained violet (#8b5cf6) for voice waveform and model graph nodes, subtle warm amber accents for ignored seals and caution marks.
Color palette: Deep slate navy background, electric cyan glow, vivid royal blue, emerald verification green, restrained violet and amber accents.
Text (verbatim): Include only this crisp modern badge if text is rendered: "v1.0.28.0". Do not generate any messy or garbled text.
Constraints: No messy watermarks, no cartoon characters, no distorted hands/faces, no external trademark logos, ultra-high resolution and crystal-clear visual hierarchy.
```
