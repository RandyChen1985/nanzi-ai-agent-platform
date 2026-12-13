# NanZi AI Agent Platform v1.0.27.0 Cover Info

## 封面主标题

NanZi AI Agent Platform v1.0.27.0

## 封面副标题

LDAP / AD 目录登录落地 · 文件分享三种形态（实时 / 纯净 / 目录站点） · 沙箱与浏览器空闲治理 · 团队空间只读进容器 · MCP 上下文注入

## 🎯 120 字核心引流文案（带钩子）

### 版本一：痛点反转版（推荐·公众号导读/朋友圈）
> 这一版解决的是三件「用起来别扭」的事：账号还得在平台里再建一遍，目录里改完密码平台不知道；分享出去的文件永远是创建时那份，还在更新的报表只能反复重发；沙箱和浏览器挂在后台占着内存，界面上却只说「空闲 30 分钟回收」。NanZi v1.0.27.0 把 LDAP / AD 目录登录连审计和同步日志一起打通，把文件分享拆成快照 / 实时两档并给出纯净访客页，把沙箱与浏览器的空闲计时做成看得见、能保持活跃的进度。

### 版本二：极客硬核版（技术社区/群发）
> NanZi v1.0.27.0 三条主线：①LDAP/AD 目录登录——两段 bind（服务账号检索 + 用户 DN 验密码）、登录只认证不建号、存量归位（干跑 + 确认）、登录日志与同步日志旁路落库、协议与地址拆开存储避开前置安全设备的 `ldaps://` 拦截；②分享三形态——content_mode 快照/实时只放开内容判定、纯净访客页 7 项开关由后端裁剪（`hide_meta` 保留 `mime_type` 否则 HTML/PDF 不再内联渲染）、HTML 分享按目录托管并签发 HMAC 票据（签名走路径段，因为相对引用会丢 query），同目录 css/js 终于能加载；③运行时空闲治理——沙箱空闲快照 + 保持活跃、引用倍数 2.0→1.2、浏览器空闲回收从死代码接进生命周期、团队空间以 tmpfs 遮罩 + 逐前缀 ro bind 进容器（令牌带 `-t<hash>` 后缀，撤权即换台），K8s 侧用 PVC subPath 复刻。另有 MCP 上下文属性注入（参数与出站 Header）、管理员邮件群发（逐封投递/进度/中止/按原因熔断/多进程唯一索引互斥）、工具结果长度全量可配，以及 MySQL 分享 ID 排序规则修复（错误大小写也能拿到别人的分享，还能绕过密码爆破限流）。

### 版本三：企业安全与协同版（企业集成与管理）
> 对要落地到企业目录的场景，本版的增量集中在「身份可信」与「边界可证」：目录登录只认证不建号，入职靠同步、离职靠停用，超管账号在连目录之前就被拒；登录与同步各有独立审计表，失败原因中文化，写入完全旁路、绝不影响登录与同步本身。分享侧把「谁能看」与「看到什么」拆开——实时跟随不影响路径归属、密码、有效期与作废判定；纯净页由后端裁剪，分享人、真实文件名与有效期在接口响应里就是空的，关闭下载后端点直接 403。运行时侧，团队空间以只读视图进容器，成员看不到回收站与历史版本，挂载集合变化即换容器，撤权即时生效。

## 视觉关键词

- 企业目录身份（Directory Identity）
- 实时与快照双态（Live & Snapshot）
- 纯净访客页（Clean Viewer）
- 空闲治理与回收（Idle Governance）
- 只读容器挂载（Read-only Container Mount）
- 上下文注入（Context Injection）

## 推荐用途

- GitHub Release 头图
- 微信公众号文章封面 / 焦点首图
- 技术社区（掘金、知乎、V2EX、开源中国）发版文章配图
- 官方发布宣传横幅

## 生成图路径

`docs/release/1.0.27/release-cover-v1.0.27.0.png`

## 最终生图提示词

```text
Use case: ads-marketing
Asset type: 16:9 release-note cover image, final project asset
Primary request: Create an ultra-modern, cinematic enterprise tech cover image for "NanZi AI Agent Platform v1.0.27.0" release notes. This release connects enterprise directory sign-in (LDAP/AD), gives file sharing three shapes (live, clean viewer, directory-hosted HTML site), and makes sandbox/browser idle time visible and reclaimable.
Canvas: 16:9 landscape, 2048x1152 resolution.
Scene/backdrop: A futuristic identity-and-delivery deck floating above a deep slate navy void threaded with slow cyan data streams, built from brushed dark metal and frosted glass. The mood is trustworthy enterprise integration, not spectacle. In the focal center: a tall translucent directory gateway of stacked identity rings, with a beam passing through a two-stage verification arch (a service badge on the left, a personal key on the right) that turns emerald only when both align, symbolizing two-stage LDAP bind. To the upper left: a single floating document card with a physical two-position toggle switch — one side shows a frozen crystal snapshot, the other a flowing live ribbon of data — both feeding the same small share link tag, symbolizing snapshot vs live content mode. Below it: a clean minimal viewer pane stripped of all badges and labels, with seven tiny switch chips arranged on its edge, symbolizing the pruned clean visitor page. To the right: a compact hexagonal sandbox capsule wearing a thin illuminated countdown ring that is three-quarters full, and beside it a slim browser window with a matching idle progress bar, both with a small "stay alive" pulse node, symbolizing sandbox and browser idle governance. In the lower center: a read-only directory panel being slid into a glass container through a narrow rail, with a padlock plate on its frame, symbolizing team space mounted read-only into containers. In the background corners: a thin illuminated shield mesh with a few red intrusion lines deflecting off its surface, symbolizing closed security gaps.
Subject: Enterprise directory sign-in with audit and sync logs, three-shape file sharing (live follow, clean viewer, multi-file HTML directory hosting), sandbox and browser idle visibility and reclamation, read-only team-space container mounts, MCP context injection.
Style/medium: State-of-the-art 3D digital tech render, ultra-crisp studio lighting, cinematic depth of field, balanced volumetric illumination, clean minimal enterprise UI accents, subtle glassmorphism.
Composition/framing: Balanced wide-angle landscape composition with an inspiring center of gravity, generous breathing room on the top-left for typography overlay, strictly clean and uncluttered.
Lighting/mood: Calm, trustworthy, engineering rigor; sapphire blue (#2563eb), electric cyan (#06b6d4), modern slate navy (#0f172a / #1e293b), emerald mint (#10b981) for verified identity and live state, restrained violet (#8b5cf6) for sandbox capsules, subtle warm amber accents for idle warnings and locked plates.
Color palette: Deep slate navy background, electric cyan glow, vivid royal blue, emerald verification green, restrained violet and amber accents.
Text (verbatim): Include only this crisp modern badge if text is rendered: "v1.0.27.0". Do not generate any messy or garbled text.
Constraints: No messy watermarks, no cartoon characters, no distorted hands/faces, no external trademark logos, ultra-high resolution and crystal-clear visual hierarchy.
```
