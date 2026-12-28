export const WORKBENCH_LOCAL_DRAFT_KEY_PREFIX = "nanzi:workbench-edit-draft:v1:"

export type WorkbenchIdentityAction = "none" | "reload" | "login"

export function normalizeWorkbenchUserId(raw: unknown): string | null {
  const text = raw === null || raw === undefined ? "" : String(raw).trim()
  return text || null
}

export function workbenchUserIdFromStorageValue(raw: string | null): string | null {
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown> | null
    return normalizeWorkbenchUserId(parsed?.user_id ?? parsed?.id)
  } catch {
    return null
  }
}

export function workbenchDraftStorageKey(ownerUserId: string | null | undefined): string | null {
  const owner = normalizeWorkbenchUserId(ownerUserId)
  return owner ? `${WORKBENCH_LOCAL_DRAFT_KEY_PREFIX}${owner}` : null
}

export interface WorkbenchDraftWriteTarget {
  key: string | null
  blocked: boolean
}

/**
 * 本地草稿只能写入创建它的账号。
 *
 * 正常自动保存必须 owner 与当前登录身份一致；只有显式处理“切换账号前的最后
 * 一次落盘”时才允许 preserveOwnerDraft，把旧账号的修改写回旧账号自己的 key。
 */
export function resolveWorkbenchDraftWriteTarget(
  ownerUserId: string | null | undefined,
  currentUserId: string | null | undefined,
  options: { preserveOwnerDraft?: boolean } = {},
): WorkbenchDraftWriteTarget {
  const owner = normalizeWorkbenchUserId(ownerUserId)
  if (!owner) return { key: null, blocked: false }
  const current = normalizeWorkbenchUserId(currentUserId)
  if (!options.preserveOwnerDraft && owner !== current) {
    return { key: null, blocked: true }
  }
  return { key: workbenchDraftStorageKey(owner), blocked: false }
}

/**
 * 决定身份变化后的页级动作：
 * - 首屏水合（null → 有身份）只补水，不刷新；
 * - 同一标签登出（有身份 → null）交给路由离开/卸载处理，不重复 reload；
 * - 另一标签登出（external 且身份被清空）回到登录页；
 * - 真正换号（有旧身份 → 新身份，或另一标签首次写入身份）重载当前页。
 */
export function resolveWorkbenchIdentityAction(
  establishedIdentity: string | null | undefined,
  nextIdentity: string | null | undefined,
  options: { external?: boolean } = {},
): WorkbenchIdentityAction {
  const previous = normalizeWorkbenchUserId(establishedIdentity)
  const next = normalizeWorkbenchUserId(nextIdentity)
  if (next === null) {
    return options.external ? "login" : "none"
  }
  if (previous === next) return "none"
  if (previous === null) {
    return options.external ? "reload" : "none"
  }
  return "reload"
}
