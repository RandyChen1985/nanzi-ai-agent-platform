# NanZi AI Agent Platform v1.0.25.0 Cover Info

## 封面主标题

NanZi AI Agent Platform v1.0.25.0

## 封面副标题

以底层优化、重构与技术债清理为主 · 整站视觉与设计系统统一 · 安全加固 · 工作区准备提速 · 测试与类型门禁落地

## 🎯 120 字核心引流文案（带钩子）

### 版本一：痛点反转版（推荐·公众号导读/朋友圈）
> 这一版没有新增大型功能，处理的都是长期积累的问题：审批卡片点过确认后，输入框偶尔会提前恢复输入状态；放弃审批再回来，那一轮的正文和准备步骤不见了；打个招呼也要先等十几秒建沙箱；本地跑测试只能拆成两段，根目录的类型检查不检查任何文件却返回成功。NanZi v1.0.25.0 逐项处理了这些问题：挂起轮次即时写入历史，恢复后时间线与正文一致；纯对话轮次不再创建沙箱；测试套件可一次跑通，类型检查改用真实门禁。

### 版本二：极客硬核版（技术社区/群发）
> NanZi v1.0.25.0 以重构与技术债清理为主，无大型新功能：tests 目录补全包标记，pytest tests/ 一次执行 16,872 项通过、0 失败；类型门禁由 vue-tsc --noEmit（空壳 tsconfig，检查 0 个文件）改为 CI 同款 vue-tsc -b；HITL 链路补齐挂起即时落库、审计幂等 upsert、恢复流序号单调、同轨迹快照合并；会话锁释放改为不可中断并引入令牌比对；工作区准备拆分五段计时，沙箱复用改为 30 秒存活探测窗口并按需拉起，预热与构建共用技能集合缓存键；安全侧补子进程环境白名单、工作区根校验、命令替换与 eval 递归检查、read_image realpath 鉴权与沙箱 fail-closed。新增能力仅 MCP 定义变更追踪、沙箱实例运维弹层、升级检测、脚本取凭据与图片用量统计五项。

### 版本三：企业安全与协同版（企业集成与管理）
> 对运维与安全管理来说，本版的价值在于把风险点逐个关闭、把行为口径统一：NanZi v1.0.25.0 修复了子进程继承宿主环境变量、工作区根配置不校验、命令拦截可被替换与 eval 绕过、图片读取不校验归属、沙箱不可用时降级到宿主执行五处问题；MCP 侧补充地址策略与服务归属校验；审批与提问的挂起轮次固定写入历史，shell 类命令不再提供「总是允许」，授权收到单次单参数；同时为运维补充了 MCP 工具定义变更追踪与沙箱实例管理弹层，变更与实例状态都可查、可处理。

## 视觉关键词

- 重构与治理（Refactor & Governance）
- 门禁校验（Quality Gate）
- 挂起与恢复链路（Suspend & Resume Loop）
- 分段计时（Stage Profiling）
- 安全边界与环境白名单（Security Boundary & Env Allowlist）
- 运维视图与差异记录（Ops Console & Diff Log）

## 推荐用途

- GitHub Release 头图
- 微信公众号文章封面 / 焦点首图
- 技术社区（掘金、知乎、V2EX、开源中国）发版文章配图
- 官方发布宣传横幅

## 生成图路径

`docs/release/1.0.25/release-cover-v1.0.25.0.png`

## 最终生图提示词

```text
Use case: ads-marketing
Asset type: 16:9 release-note cover image, final project asset
Primary request: Create an ultra-modern, cinematic enterprise tech cover image for "NanZi AI Agent Platform v1.0.25.0" release notes, a maintenance-and-hardening release rather than a feature release.
Canvas: 16:9 landscape, 2048x1152 resolution.
Scene/backdrop: A futuristic engineering bay made of brushed dark metal and frosted glass, floating above a deep slate navy void threaded with slow cyan data streams. The mood is precise maintenance work, not launch spectacle. In the focal center: an exposed engine block of translucent layers being serviced, with a fine lattice of pipeline steps visible inside; one section is being re-aligned by a thin beam and its seams close cleanly, symbolizing structural refactoring. Behind it: a quality gate shaped as a slim illuminated archway with a checklist hologram, a small stream of glowing test dots passing through it in an unbroken line, one dot bouncing off the gate and returning to the queue, symbolizing an enforced quality gate. To the left: a pause card suspended in mid-air with a resuming stream of ordered event dots flowing out of it in strict sequence, symbolizing suspend-and-resume consistency. To the right: a sealed hexagonal sandbox chamber with a reinforced boundary ring and a compact allowlist grid of tiny permitted icons, several blocked paths turning red at the wall, symbolizing hardened sandbox boundaries. In the foreground: a stopwatch split into five labeled segments above a workspace tile that lights up lazily only when touched, symbolizing stage profiling and lazy provisioning; beside it a small observability panel showing a short list of detected definition differences with teal fingerprint slips, symbolizing change tracking.
Subject: Refactoring and technical-debt cleanup, enforced test and type gates, human-in-the-loop consistency, workspace stage profiling and lazy provisioning, sandbox security hardening, operational visibility.
Style/medium: State-of-the-art 3D digital tech render, ultra-crisp studio lighting, cinematic depth of field, balanced volumetric illumination, clean minimal enterprise UI accents, subtle glassmorphism.
Composition/framing: Balanced wide-angle landscape composition with an inspiring center of gravity, generous breathing room on the top-left for typography overlay, strictly clean and uncluttered.
Lighting/mood: Calm, deterministic, engineering rigor; sapphire blue (#2563eb), electric cyan (#06b6d4), modern slate navy (#0f172a / #1e293b), emerald mint (#10b981) for passing gates and verified seals, restrained violet (#8b5cf6) for refactored layers, subtle warm amber accents for pending approvals and detected changes.
Color palette: Deep slate navy background, electric cyan glow, vivid royal blue, emerald verification green, restrained violet and amber accents.
Text (verbatim): Include only this crisp modern badge if text is rendered: "v1.0.25.0". Do not generate any messy or garbled text.
Constraints: No messy watermarks, no cartoon characters, no distorted hands/faces, no external trademark logos, ultra-high resolution and crystal-clear visual hierarchy.
```
