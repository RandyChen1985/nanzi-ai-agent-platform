import {
  WORKBENCH_CATALOG,
  WORKBENCH_MAX_VIEWS,
  WORKBENCH_MAX_WIDGETS_PER_VIEW,
  WORKBENCH_SPAN_OPTIONS,
} from "@/constants/workbenchCatalog"
import { isSafeWorkbenchQuickLinkUrl } from "@/utils/workbenchFavoriteLinks"

const ALLOWED_WIDGET_TYPES: Set<string> = new Set(WORKBENCH_CATALOG.map((item) => item.type))
const ALLOWED_SPANS: Set<number> = new Set(WORKBENCH_SPAN_OPTIONS.map((opt) => opt.span))
const PERSONAL_WIDGET_ID_RE = /^[A-Za-z0-9_-]{1,64}$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value)
}

/**
 * 本地草稿 / JSON 备份都是「不受服务端校验保护」的入口。
 * 这里先按服务端同样的边界做结构校验，避免坏数据进入 Canvas 后才报错；
 * 返回 null 表示通过，否则返回面向用户的错误文案。
 */
export function validateWorkbenchViewsForRestore(raw: unknown): string | null {
  if (!Array.isArray(raw) || raw.length === 0) return "缺少 views 数组"
  if (raw.length > WORKBENCH_MAX_VIEWS) return `最多允许 ${WORKBENCH_MAX_VIEWS} 个工作台视图`
  const viewIds = new Set<string>()
  const widgetIds = new Set<string>()
  for (let viewIndex = 0; viewIndex < raw.length; viewIndex += 1) {
    const view = raw[viewIndex]
    if (!isRecord(view)) return `第 ${viewIndex + 1} 个视图结构不正确`
    if (typeof view.id !== "string" || !view.id.trim() || view.id.length > 64) {
      return `第 ${viewIndex + 1} 个视图缺少有效 ID`
    }
    if (viewIds.has(view.id)) return "存在重复的视图 ID"
    viewIds.add(view.id)
    if (typeof view.name !== "string" || !view.name.trim() || view.name.trim().length > 32) {
      return `第 ${viewIndex + 1} 个视图名称无效`
    }
    if (!Array.isArray(view.widgets)) return `视图「${view.name}」缺少组件数组`
    if (view.widgets.length > WORKBENCH_MAX_WIDGETS_PER_VIEW) {
      return `视图「${view.name}」超过 ${WORKBENCH_MAX_WIDGETS_PER_VIEW} 个组件`
    }
    for (let widgetIndex = 0; widgetIndex < view.widgets.length; widgetIndex += 1) {
      const widget = view.widgets[widgetIndex]
      if (!isRecord(widget)) return `视图「${view.name}」的第 ${widgetIndex + 1} 个组件结构不正确`
      if (typeof widget.id !== "string" || !widget.id.trim() || widget.id.length > 64) {
        return `视图「${view.name}」的第 ${widgetIndex + 1} 个组件缺少有效 ID`
      }
      if (widgetIds.has(widget.id)) return `视图「${view.name}」存在重复的组件 ID`
      widgetIds.add(widget.id)
      if (typeof widget.type !== "string" || !ALLOWED_WIDGET_TYPES.has(widget.type)) {
        return `视图「${view.name}」包含不支持的组件类型：${String(widget.type)}`
      }
      if (
        (widget.type === "notes" || widget.type === "focus_countdown") &&
        !PERSONAL_WIDGET_ID_RE.test(widget.id)
      ) {
        return `视图「${view.name}」的个人组件 ID 格式无效（仅允许字母、数字、下划线与连字符）`
      }
      if (typeof widget.title !== "string" || widget.title.length > 60) {
        return `视图「${view.name}」的组件标题无效`
      }
      if (typeof widget.span !== "number" || !ALLOWED_SPANS.has(widget.span)) {
        return `视图「${view.name}」的组件宽度无效`
      }
      if (widget.config !== undefined && widget.config !== null && !isRecord(widget.config)) {
        return `视图「${view.name}」的组件配置结构不正确`
      }
      if (widget.type === "quick_links" && isRecord(widget.config) && widget.config.links !== undefined) {
        if (!Array.isArray(widget.config.links)) {
          return `视图「${view.name}」的快捷入口配置结构不正确`
        }
        for (const link of widget.config.links) {
          if (!isRecord(link)) {
            return `视图「${view.name}」的快捷入口包含无效条目`
          }
          if (link.url !== undefined && String(link.url).trim() !== "" && !isSafeWorkbenchQuickLinkUrl(link.url)) {
            return `视图「${view.name}」的快捷入口包含不安全或不支持的链接地址`
          }
        }
      }
      if (widget.hide_header !== undefined && typeof widget.hide_header !== "boolean") {
        return `视图「${view.name}」的组件头部显示设置无效`
      }
      if (
        widget.height_px !== undefined &&
        widget.height_px !== null &&
        (typeof widget.height_px !== "number" || !Number.isFinite(widget.height_px))
      ) {
        return `视图「${view.name}」的组件高度无效`
      }
    }
  }
  return null
}
