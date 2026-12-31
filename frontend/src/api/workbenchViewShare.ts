import axios from "@/utils/axios"
import type { WorkbenchLayoutPayload, WorkbenchView } from "@/types/workbench"

export type WorkbenchShareTargetType = "user" | "department" | "role"
export type WorkbenchShareStatus = "PENDING" | "ACCEPTED"

export interface WorkbenchShareTargetOption {
  id: number
  name: string
  user_name?: string
  department?: string
  description?: string
  code?: string
  member_count?: number
}

export interface WorkbenchShareTargetSummary {
  type: WorkbenchShareTargetType
  id: number
  name: string
  member_count?: number
}

export interface WorkbenchShareTargetScopePayload {
  user_ids: number[]
  department_ids: number[]
  role_ids: number[]
}

export interface WorkbenchShareSendPayload extends WorkbenchShareTargetScopePayload {
  view_id: string
  message?: string | null
}

export interface WorkbenchShareTargetPreview {
  recipient_count: number
  max_recipients: number
  allowed: boolean
}

export interface WorkbenchShareReceivedItem {
  id: string
  share_id: string
  source_user_id: number
  source_user_name?: string | null
  source_real_name?: string | null
  source_department?: string
  view: WorkbenchView
  message?: string | null
  status: WorkbenchShareStatus
  saved_view_id: string | null
  created_at?: string | null
  responded_at?: string | null
}

export interface WorkbenchShareReceivedPayload {
  items: WorkbenchShareReceivedItem[]
  pending_count: number
  total: number
}

export interface WorkbenchShareSentItem {
  id: string
  view_id: string
  view_name: string
  message?: string | null
  targets: WorkbenchShareTargetSummary[]
  recipient_count: number
  saved_count: number
  pending_count: number
  created_at?: string | null
}

export interface WorkbenchShareSentPayload {
  items: WorkbenchShareSentItem[]
  total: number
}

export interface WorkbenchViewShareSummary {
  received_pending: number
  sent_total: number
}

export interface WorkbenchShareAcceptResult {
  share_id: string
  saved_view_id: string
  saved_view_name: string
  layout: WorkbenchLayoutPayload
}

export async function fetchWorkbenchShareTargets(
  targetType: WorkbenchShareTargetType,
  keyword = "",
  limit = 30,
): Promise<{ target_type: WorkbenchShareTargetType; items: WorkbenchShareTargetOption[] }> {
  const response = await axios.get("/api/portal/workbench/view-shares/targets", {
    params: { target_type: targetType, keyword, limit },
  })
  const data = response.data?.data || {}
  return {
    target_type: data.target_type || targetType,
    items: Array.isArray(data.items) ? data.items : [],
  }
}

export async function previewWorkbenchShareTargets(
  payload: WorkbenchShareTargetScopePayload,
): Promise<WorkbenchShareTargetPreview> {
  const response = await axios.post("/api/portal/workbench/view-shares/preview", payload)
  return (
    response.data?.data || {
      recipient_count: 0,
      max_recipients: 200,
      allowed: false,
    }
  )
}

export async function createWorkbenchViewShare(
  payload: WorkbenchShareSendPayload,
): Promise<{
  id: string
  view_id: string
  view_name: string
  recipient_count: number
  targets: WorkbenchShareTargetSummary[]
  created_at?: string | null
}> {
  const response = await axios.post("/api/portal/workbench/view-shares", payload)
  return response.data?.data || {}
}

export async function fetchReceivedWorkbenchShares(
  status = "all",
  limit = 100,
  offset = 0,
): Promise<WorkbenchShareReceivedPayload> {
  const response = await axios.get("/api/portal/workbench/view-shares/received", {
    params: { status, limit, offset },
  })
  const data = response.data?.data || {}
  return {
    items: Array.isArray(data.items) ? data.items : [],
    pending_count: Number(data.pending_count || 0),
    total: Number(data.total || 0),
  }
}

export async function acceptWorkbenchViewShare(
  shareId: string,
  name: string,
): Promise<WorkbenchShareAcceptResult> {
  const response = await axios.post(
    `/api/portal/workbench/view-shares/received/${shareId}/accept`,
    { name },
  )
  return response.data?.data || {}
}

export async function fetchSentWorkbenchShares(
  limit = 100,
  offset = 0,
): Promise<WorkbenchShareSentPayload> {
  const response = await axios.get("/api/portal/workbench/view-shares/sent", {
    params: { limit, offset },
  })
  const data = response.data?.data || {}
  return {
    items: Array.isArray(data.items) ? data.items : [],
    total: Number(data.total || 0),
  }
}

export async function fetchWorkbenchViewShareSummary(): Promise<WorkbenchViewShareSummary> {
  const response = await axios.get("/api/portal/workbench/view-shares/summary")
  const data = response.data?.data || {}
  return {
    received_pending: Number(data.received_pending || 0),
    sent_total: Number(data.sent_total || 0),
  }
}

export function workbenchShareErrorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === "string" && detail.trim() ? detail : fallback
}
