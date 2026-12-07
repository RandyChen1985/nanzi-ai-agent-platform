/**
 * 只读宿主的文件预览接线（聊天日志 / 公开分享会话 / 分享文件页 / 智能体历史弹窗共用）。
 *
 * 这些宿主都渲染 `MessageRenderer` 但**不挂 CanvasPanel**，此前 PDF / Office / 图片 /
 * HTML 链接会被渲染器 `emit('open-canvas')` + `preventDefault()` 后无声失败。接上本
 * composable 后统一走只读预览弹窗；未接的宿主则由渲染器的 `canOpenCanvas` 兜底退回
 * 浏览器默认行为。
 *
 * 逻辑只此一份：产物链接与画布事件两条入口都在这里收敛，避免各页面各写一套判定。
 */
import { ref } from 'vue'
import type { LogFilePreviewPayload } from '@/components/chat/LogFilePreviewModal.vue'
import { normalizeGeneratedFileHref } from '@/utils/generatedFileUrl'
import { resolveGeneratedPreviewPlan } from '@/utils/generatedFilePreviewPlan'
import { resolveDocumentViewerMime } from '@/utils/documentPreviewFormats'

export function useReadonlyFilePreview() {
  const filePreview = ref<LogFilePreviewPayload | null>(null)

  const openFilePreview = (payload: LogFilePreviewPayload) => {
    filePreview.value = payload
  }

  const closeFilePreview = () => {
    filePreview.value = null
  }

  /** `MessageRenderer` 的 `open-canvas`：PDF / Office / 图片 / HTML / CSV 链接与图片点击 */
  const handleCanvasPreview = (payload: {
    type: string
    title?: string
    content: string
    documentMeta?: { filename: string; mime?: string; size?: number }
  }) => {
    const name = payload.title || payload.documentMeta?.filename || '文件预览'
    openFilePreview({
      type: payload.type,
      title: name,
      // 历史消息里的产物链接可能带旧域名或容器内 host，归一成同源相对路径，
      // 避免 PDF / Office / HTML / CSV 产物被当成跨域外链（非产物链接原样透传）。
      content: normalizeGeneratedFileHref(payload.content),
      documentMeta: payload.documentMeta,
    })
  }

  /** `MessageRenderer` 的 `preview-generated-file`：产物里 `.md/.json/.txt` 这类文本链接 */
  const handleGeneratedFilePreview = (payload: { url: string; name: string }) => {
    const plan = resolveGeneratedPreviewPlan(payload.name)
    const name = payload.name || '文件'
    openFilePreview({
      type: plan.canvasType || '',
      title: name,
      // 归一成同源相对路径（/api/v1/chat/generated-files/...），避免因带 host 被预览弹窗误判成外链而跳过抓取
      content: normalizeGeneratedFileHref(payload.url),
      documentMeta: {
        filename: name,
        mime: resolveDocumentViewerMime(name),
      },
    })
  }

  return {
    filePreview,
    openFilePreview,
    closeFilePreview,
    handleCanvasPreview,
    handleGeneratedFilePreview,
  }
}
