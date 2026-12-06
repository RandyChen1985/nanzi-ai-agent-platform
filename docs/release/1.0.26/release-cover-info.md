# NanZi AI Agent Platform v1.0.26.0 Cover Info

## 封面主标题

NanZi AI Agent Platform v1.0.26.0

## 封面副标题

团队共享空间落地 · 沙箱身份收敛为「用户 + 用户权限」 · 公共技能零复制直挂 · 移动端重做 · 安全缺口收口

## 🎯 120 字核心引流文案（带钩子）

### 版本一：痛点反转版（推荐·公众号导读/朋友圈）
> 这一版解决的是「多人、多端、多沙箱」三件事带来的混乱：同事之间没法安全地共享一个目录；换个智能体就多一台沙箱，面板上看着有、聊天里说没有；手机上打开系统概览和智能体中心，表格横着滚、按钮点不到。NanZi v1.0.26.0 把团队空间做成目录级授权并让 AI 直接读写团队目录，把沙箱身份收敛成「一个用户固定一台」，并按方案 A 重做了十三个页面的移动端。

### 版本二：极客硬核版（技术社区/群发）
> NanZi v1.0.26.0 的主线是团队共享空间与沙箱链路收敛。团队空间新增目录级授权与向下继承（人/部门/角色三档对象、只读/可编辑两档权限），资源化 ref 把绝对路径赶出地址栏，AI 可经宿主文件工具与 Office 工具读写团队目录且覆盖写自动留历史副本；沙箱侧把公共技能改为 tmpfs/emptyDir 逐技能只读直挂、彻底关闭 tar 复制，会话技能快照物化整体下线（净删约一千行），容器名令牌不再掺入智能体白名单与智能体级禁用，于是「换智能体就多一台、状态浮标误报」连根消失；同时修掉创建/懒加载/复用链路上 11 项缺陷、Bash 超时到点 kill 进程组、挂载签名纳入目录版本身份。前端按方案 A 完成 13 个页面与场景的移动端重做，并关闭 SPA 静态兜底路径穿越、分享 raw 的 .xhtml 同源 XSS、团队空间保留名绕过与目录复制软链外带四处安全缺口。

### 版本三：企业安全与协同版（企业集成与管理）
> 对要落地到团队的场景，本版的增量集中在「协作可控」与「边界可证」：目录级授权支持人、部门、角色三档对象与只读/可编辑两档权限，并向下继承；撤权即时收敛，不依赖缓存过期；悬挂授权随成员与部门调整自动清理；保留名、软链、点目录与递归读取四类绕过逐条封堵。AI 写入团队目录时覆盖写自动留历史副本，可预览可回滚。沙箱侧一个用户固定一台、归属在服务端硬校验，普通用户此前整体 403 的「我的沙箱」已开通并支持自助停止与重启。数据库侧新增四组迁移，其中 MySQL 排序规则修正解决大小写不敏感导致的授权错位。

## 视觉关键词

- 团队共享空间（Team Shared Space）
- 目录级授权与继承（Directory-level ACL & Inheritance）
- 一个用户一台沙箱（Fixed Sandbox Identity）
- 零复制只读直挂（Zero-copy Read-only Mount）
- 移动端重做（Mobile-first Redesign）
- 安全边界收敛（Security Boundary Hardening）

## 推荐用途

- GitHub Release 头图
- 微信公众号文章封面 / 焦点首图
- 技术社区（掘金、知乎、V2EX、开源中国）发版文章配图
- 官方发布宣传横幅

## 生成图路径

`docs/release/1.0.26/release-cover-v1.0.26.0.png`

## 最终生图提示词

```text
Use case: ads-marketing
Asset type: 16:9 release-note cover image, final project asset
Primary request: Create an ultra-modern, cinematic enterprise tech cover image for "NanZi AI Agent Platform v1.0.26.0" release notes. This release enables team-shared workspaces and collapses messy per-agent sandbox sprawl into one sandbox per user, alongside a mobile redesign.
Canvas: 16:9 landscape, 2048x1152 resolution.
Scene/backdrop: A futuristic collaboration deck floating above a deep slate navy void threaded with slow cyan data streams, built from brushed dark metal and frosted glass. The mood is orderly teamwork, not spectacle. In the focal center: a translucent shared file cabinet of stacked directory panels, each panel wearing a small permission badge (person, department, team icons) and a flow of inheritance arrows descending from a top folder to its children, symbolizing directory-level authorization with inheritance. One panel is being unlocked by a slim beam and its badge turns from amber to emerald, symbolizing instant revocation and grant. To the left: a single compact hexagonal sandbox capsule with a steady identity tag on its rim, while several ghosted duplicate capsules fade out behind it, symbolizing sandbox identity collapsing from many to one. To the right: a wall of read-only skill plates mounted on rails with individual locking bars and no copying machinery, symbolizing zero-copy read-only skill mounts. In the foreground: a floating slate smartphone showing responsive cards and a bottom sheet, mirrored by a small tablet and a desktop panel in a tidy three-device arc, symbolizing the mobile redesign across pages. In the background corners: a thin illuminated shield mesh with a few red intrusion lines deflecting off its surface, symbolizing closed security gaps.
Subject: Team shared space with directory-level ACL, one-sandbox-per-user identity convergence, zero-copy read-only skill mounting, mobile-first responsive redesign, security hardening.
Style/medium: State-of-the-art 3D digital tech render, ultra-crisp studio lighting, cinematic depth of field, balanced volumetric illumination, clean minimal enterprise UI accents, subtle glassmorphism.
Composition/framing: Balanced wide-angle landscape composition with an inspiring center of gravity, generous breathing room on the top-left for typography overlay, strictly clean and uncluttered.
Lighting/mood: Calm, collaborative, engineering rigor; sapphire blue (#2563eb), electric cyan (#06b6d4), modern slate navy (#0f172a / #1e293b), emerald mint (#10b981) for granted permissions and verified identity, restrained violet (#8b5cf6) for sandbox capsules, subtle warm amber accents for pending grants and locked plates.
Color palette: Deep slate navy background, electric cyan glow, vivid royal blue, emerald verification green, restrained violet and amber accents.
Text (verbatim): Include only this crisp modern badge if text is rendered: "v1.0.26.0". Do not generate any messy or garbled text.
Constraints: No messy watermarks, no cartoon characters, no distorted hands/faces, no external trademark logos, ultra-high resolution and crystal-clear visual hierarchy.
```
