# NanZi AI Agent Platform v1.0.29.0 Cover Info

## 封面主标题

NanZi AI Agent Platform v1.0.29.0

## 封面副标题

个人工作台 12 栏自定义画布 · 24 款组件与模板中心 · 模型凭据中心与协议 · 技能环境变量绑定 · ChatBI 全链路强隔离 · 无人值守审批 · 团队目录分享

## 🎯 核心引流文案（带钩子）

### 版本一：痛点反转版（推荐·公众号导读/朋友圈）
> 这一版解决的是三件「一直将就」的事：工作台是固定卡片墙，重要的报表、文件、待办散落在各处，想按自己的习惯摆一摆却做不到；模型 Key 散在每一条模型里，换一把 Key 要改一遍，用凭据中心统一管又接不上模型；团队空间的文件想发个链接给同事，要么发不出去，要么发出去就绕过了权限复核。NanZi v1.0.29.0 把个人工作台重做成 12 栏自由画布（24 款组件、8 套模板、多视图与隐藏头部），把模型 API Key 和 Embedding 配置收进凭据中心，把技能环境变量做成可视化绑定与单命令注入，还带来 ChatBI 绑定数据集强隔离、无人值守审批、团队目录分享与 401 轮询风暴治理。

### 版本二：极客硬核版（技术社区/群发）
> NanZi v1.0.29.0 三条主线：①工作台——12 栏自由网格，拖拽排布/宽度分档/36px 行轨调高，24 款组件，多视图（上限 8）+ 固定默认视图，布局 `revision` 乐观锁（冲突 409），个人卡片状态改存账号级 Redis 按「用户 + widget id」隔离，每卡可隐藏头部；②凭据与模型——`api_key_credential_id` 引用系统共享凭据（失效直接报错、不回退旧 Key）、`api_protocol` 支持 Chat Completions / Responses、`custom_headers` 支持固定值 / 上下文属性 / 凭据引用并加密存储、Embedding 改为「模型管理 / 手动填写」二选一；技能侧新增环境变量四类来源绑定、Bash 单命令作用域注入（0600 临时文件子 Shell 读完即删）与 AST/Bash 凭据规范扫描体检，技能目录常驻系统提示词且三项预算可配；③边界——新增 `approval_mode=unattended` 并设为定时任务默认（硬拒绝保留，非法值回退请求批准），ChatBI 相对时间门禁改由 sqlglot AST 精化并拆分保守放行版、绑定数据集全链路强隔离、显式 `query_role=probe`，团队空间文件/目录分享每次访问按当前权限复核，写入走 256 条带锁 + 临时文件 fsync + 原子替换，同时补 11 组迁移（V238–V248 / PG V136–V146）。

### 版本三：企业安全与协同版（企业集成与管理）
> 对要落到生产环境的使用，本版的增量集中在「凭据可管、权限可证、并发可控」：模型 API Key 与自定义请求头都从凭据中心取用（凭据不可用直接报错、不回退手填值），`allowed_hosts` 按最终请求地址校验，请求头与模型探测结果脱敏；技能凭据注入收紧到白名单目录、真实文件校验与透明审计，禁用 / 无权限技能从界面到后端读取全链路隐藏，发布与分享的清理改为事务提交后执行；团队空间文件与目录链接分享创建与每次访客访问都复核分享人当前读权限，写入覆盖原生 Write/Edit、Office、上传、重命名、删除与解压，统一条带锁与原子替换；新增「无人值守」审批默认用于定时任务但保留全部硬性拒绝，删除策略对不可静态解析的命令 fail-closed；认证失效后活跃任务、运行状态、在线用户与通知轮询立即停止并在重新鉴权后恢复，嵌入页与门户跨标签隔离。

## 视觉关键词

- 自由网格工作台（12-Column Workbench Canvas）
- 组件库与模板（Widget Library & Templates）
- 凭据中心与协议（Credential Center & API Protocol）
- 技能环境变量绑定（Skill Env Binding）
- ChatBI 强隔离（ChatBI Dataset Isolation）
- 无人值守审批（Unattended Approval）
- 团队目录分享（Team Directory Sharing）

## 推荐用途

- GitHub Release 头图
- 微信公众号文章封面 / 焦点首图
- 技术社区（掘金、知乎、V2EX、开源中国）发版文章配图
- 官方发布宣传横幅

## 生成图路径

`docs/release/1.0.29/release-cover-v1.0.29.0.png`

## 最终生图提示词

```text
Use case: ads-marketing
Asset type: 16:9 release-note cover image, final project asset
Primary request: Create an ultra-modern, cinematic enterprise tech cover image for "NanZi AI Agent Platform v1.0.29.0" release notes. This release rebuilds the personal workbench into a 12-column free-grid canvas with 24 widgets, templates and hideable card headers, unifies model credentials and Embedding configuration in a credential center with Chat Completions / Responses protocol support and custom request headers, adds skill environment-variable binding with credential auditing and a resident skill catalog, hardens ChatBI dataset binding and relative-time gates, introduces an unattended approval mode, and enables team-space file and directory link sharing with write locks and atomic writes.
Canvas: 16:9 landscape, 2048x1152 resolution.
Scene/backdrop: A serene, high-craft engineering cockpit floating above a deep slate navy void threaded with slow cyan data streams, built from brushed dark metal and frosted glass. The mood is calm control and trustworthy precision. In the focal center: a glowing 12-column modular workbench grid of glass cards at varying widths and heights, some cards gently lifted in a drag state with subtle 36px alignment guides, symbolizing the customizable canvas. To the upper left: a floating widget library panel with a tidy grid of minimal component glyphs and a template preview thumbnail, symbolizing 24 widgets and the template center. To the right: a luminous key-shaped credential node feeding several model cards below it through thin light lines, with small protocol badges "Chat" and "Responses", symbolizing the credential center and model protocol support. In the lower left: a terminal block wrapped by a soft shield outline with three small variable pills and a checklist seal, symbolizing skill environment binding and credential auditing. In the lower right: a compact database cylinder ringed by a bright isolation boundary, next to a toggled approval switch held inside a protective hexagonal frame, symbolizing ChatBI isolation and unattended approval. In the background corners: a thin illuminated shield mesh and a folded folder glyph with a link chain, symbolizing hardened boundaries and team directory sharing.
Subject: 12-column customizable workbench with 24 widgets and templates, credential center and model protocol support, skill environment-variable binding and auditing, ChatBI dataset isolation, unattended approval mode, team-space directory sharing, hardened concurrency and boundaries.
Style/medium: State-of-the-art 3D digital tech render, ultra-crisp studio lighting, cinematic depth of field, balanced volumetric illumination, clean minimal enterprise UI accents, subtle glassmorphism.
Composition/framing: Balanced wide-angle landscape composition with an inspiring center of gravity, generous breathing room on the top-left for typography overlay, strictly clean and uncluttered.
Lighting/mood: Calm, trustworthy engineering rigor; sapphire blue (#2563eb), electric cyan (#06b6d4), modern slate navy (#0f172a / #1e293b), emerald mint (#10b981) for verified state and checks, restrained violet (#8b5cf6) for skill variables and canvas accents, subtle warm amber accents for caution switches.
Color palette: Deep slate navy background, electric cyan glow, vivid royal blue, emerald verification green, restrained violet and amber accents.
Text (verbatim): Include only this crisp modern badge if text is rendered: "v1.0.29.0". Do not generate any messy or garbled text.
Constraints: No messy watermarks, no cartoon characters, no distorted hands/faces, no external trademark logos, ultra-high resolution and crystal-clear visual hierarchy.
```
