/**
 * 分享页目录（问题导航）的折叠偏好：纯函数，零依赖，node 可以直接跑。
 *
 * 抽出来的理由和 `shareExpiry` 一样——「几档形态、在什么宽度下默认哪一档」这类规则
 * 一定要能被行为测试覆盖。写死在组件里就只能靠肉眼点浏览器，改一次断点就可能把
 * 移动端默认成展开态，把 720px 的正文挤到 400px。
 */

export type TocMode = 'expand' | 'rail' | 'hidden' | 'float'

/** localStorage 键：只存 UI 偏好，访问令牌仍然只走 sessionStorage。 */
export const TOC_MODE_STORAGE_KEY = 'share:toc-mode'

/** 低于这个宽度默认收成图标条：双列开始挤压正文的临界点。 */
export const TOC_RAIL_MAX_WIDTH = 1080
/** 低于这个宽度直接收起：单列阅读，目录改成顶栏浮层。 */
export const TOC_HIDDEN_MAX_WIDTH = 820

const TOC_MODES: TocMode[] = ['expand', 'rail', 'hidden', 'float']

/** 是不是合法的形态值（localStorage 里可能存着旧版本/手改的脏数据）。 */
export function isTocMode(value: unknown): value is TocMode {
  return typeof value === 'string' && (TOC_MODES as string[]).includes(value)
}

/**
 * 决定首屏用哪一档：**用户显式选过就以偏好为准**，没有偏好才按宽度猜。
 *
 * 顺序很重要：先认偏好，再按宽度兜底。反过来会出现「用户在手机上收起了目录、
 * 换到桌面又被强行展开」——偏好被设备宽度覆盖，等于没记住。
 */
export function resolveDefaultTocMode(
  viewportWidth: number,
  saved?: string | null,
): TocMode {
  if (isTocMode(saved)) return saved
  const width = Number.isFinite(viewportWidth) ? viewportWidth : 0
  if (width > 0 && width < TOC_HIDDEN_MAX_WIDTH) return 'hidden'
  if (width > 0 && width < TOC_RAIL_MAX_WIDTH) return 'rail'
  return 'expand'
}

/** 读偏好：存储不可用（隐私模式、iframe 被拦）或值非法时返回 null，由调用方兜底。 */
export function readTocMode(storage?: Storage | null): TocMode | null {
  if (!storage) return null
  try {
    const raw = storage.getItem(TOC_MODE_STORAGE_KEY)
    return isTocMode(raw) ? raw : null
  } catch {
    return null
  }
}

/** 写偏好：写不进去也不算失败，本次会话内存里仍然生效。 */
export function writeTocMode(mode: TocMode, storage?: Storage | null): void {
  if (!storage || !isTocMode(mode)) return
  try {
    storage.setItem(TOC_MODE_STORAGE_KEY, mode)
  } catch {
    /* 隐私模式 / 配额满：偏好只是体验优化 */
  }
}
