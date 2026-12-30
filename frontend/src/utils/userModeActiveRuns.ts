/**
 * 用户模式侧栏的会话运行态。
 *
 * 侧栏在平台各页面常驻；这里只做「服务端数据 → 可展示状态」的归一化，
 * 轮询生命周期由 userModeActiveRunsRuntime 统一接线。
 */
import type { ActiveRunItem, ActiveRunsSnapshot } from "@/composables/chat/useActiveRuns"

export interface UserModeActiveRunStates {
  runningConversationIds: string[]
  staleConversationIds: string[]
}

const text = (value: unknown): string => String(value ?? "").trim()

/** 与 EmbedChat 同口径：未知 state 归为 active；同一会话只保留一条，active 优先。 */
const normalizeActiveRunItems = (items: readonly ActiveRunItem[]): ActiveRunItem[] => {
  const byId = new Map<string, ActiveRunItem>()
  for (const item of items) {
    const id = text(item?.conversation_id)
    if (!id) continue
    const state = item.state === "stale" ? "stale" : "active"
    const existing = byId.get(id)
    if (existing && (existing.state === "active" || state === "stale")) continue
    byId.set(id, { ...item, conversation_id: id, state })
  }
  return Array.from(byId.values())
}

/**
 * 归一化 GET /api/v1/chat/active-runs 的 data 部分。
 *
 * 与 EmbedChat 的解析口径保持一致：state 只有明确的 "stale" 才算僵死，
 * 未知值一律按 active 处理；缺失/空白会话 ID 的条目丢弃。
 */
export function parseActiveRunsPayload(payload: unknown): ActiveRunsSnapshot {
  const source = payload && typeof payload === "object" ? (payload as Record<string, any>) : {}
  const rawItems = Array.isArray(source.items) ? source.items : []
  const items: ActiveRunItem[] = []

  for (const raw of rawItems) {
    if (!raw || typeof raw !== "object") continue
    const item = raw as Record<string, any>
    const conversationId = text(item.conversation_id)
    if (!conversationId) continue
    items.push({
      conversation_id: conversationId,
      trace_id: typeof item.trace_id === "string" ? item.trace_id : null,
      ttl_seconds: typeof item.ttl_seconds === "number" ? item.ttl_seconds : null,
      state: item.state === "stale" ? "stale" : "active",
    })
  }

  return {
    ttlSeconds: Number(source.ttl_seconds || 0) || 0,
    staleBeforeTtlSeconds: Number(source.stale_before_ttl_seconds || 0) || 0,
    items: normalizeActiveRunItems(items),
  }
}

/** 把运行中 / 疑似僵死状态转成与 ChatHistorySidebar 同口径的 ID 列表。 */
export function buildUserModeActiveRunStates(
  items: readonly ActiveRunItem[],
): UserModeActiveRunStates {
  const running = new Set<string>()
  const stale = new Set<string>()
  for (const item of normalizeActiveRunItems(items)) {
    const id = item.conversation_id
    if (item.state === "stale") stale.add(id)
    else running.add(id)
  }
  return {
    runningConversationIds: Array.from(running),
    staleConversationIds: Array.from(stale),
  }
}
