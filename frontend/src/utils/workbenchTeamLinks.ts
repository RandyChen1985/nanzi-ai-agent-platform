import type { LogFilePreviewPayload } from "@/components/chat/LogFilePreviewModal.vue"
import { resolveDocumentViewerMime } from "./documentPreviewFormats.ts"
import { resolveGeneratedPreviewPlan } from "./generatedFilePreviewPlan.ts"

export interface TeamRecentPreviewFile {
  name: string
  ref: string
}

/**
 * 团队空间最近更新卡片直接用现有只读预览弹窗打开文件。
 *
 * `/fs/preview` 与 `/fs/download` 都支持 `ref`，不需要先把文件跳到工作空间页；
 * 也不依赖服务器绝对路径，避免把管理员可浏览但 ref 表达不出的路径交给前端。
 */
export function buildTeamRecentFilePreviewPayload(file: TeamRecentPreviewFile): LogFilePreviewPayload {
  const name = String(file?.name || "文件预览").trim() || "文件预览"
  const ref = String(file?.ref || "").trim()
  const encodedRef = ref ? encodeURIComponent(ref) : ""
  const plan = resolveGeneratedPreviewPlan(name)
  return {
    type: plan.canvasType || "",
    title: name,
    content: encodedRef ? `/api/v1/chat/fs/preview?ref=${encodedRef}` : "",
    documentMeta: {
      filename: name,
      mime: resolveDocumentViewerMime(name),
    },
    downloadUrl: encodedRef ? `/api/v1/chat/fs/download?ref=${encodedRef}` : "",
  }
}
