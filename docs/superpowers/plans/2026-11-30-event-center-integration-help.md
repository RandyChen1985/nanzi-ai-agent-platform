# 事件中心对接帮助 Implementation Plan

> **For agentic workers:** 本计划已按任务落地；对照 `docs/superpowers/specs/2026-11-30-event-center-integration-help-design.md`。

**Goal:** 事件中心补齐管理员操作帮助面板，以及可复制/下载的通用与本源对接 Markdown（含查结局闭环）。

**Architecture:** 前端共享 `eventIntegrationGuide.ts` 生成 MD；`EventCenterOpsHelpDrawer` 服务管理员；`EventIntegrationGuideExportModal` 复制/下载；配置可读 MD 追加短对接提示。无新后端 API、无公开分享链接。

**Tech Stack:** Vue 3 + TypeScript；pytest 前端契约（`no_infrastructure`）。

## Global Constraints

- 密钥不以明文写入对接文档（占位符 `<SOURCE_SECRET>`）
- 与「导出/导入 MD」配置交换入口分离
- 平台不做主动回调；对接方轮询 outcome

## Tasks

- [x] 设计文档
- [x] `eventIntegrationGuide.ts`
- [x] OpsHelpDrawer + ExportModal
- [x] 接线 EventSources / EventSourceDetail
- [x] `render_readable_body` 追加外部对接段
- [x] 契约测试 + CHECKLIST
