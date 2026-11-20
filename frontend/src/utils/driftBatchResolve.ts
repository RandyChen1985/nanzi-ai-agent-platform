/**
 * Schema 漂移「一键收录新增字段」前端切批：
 * 上千条 AI 字段若单次 HTTP 请求跑完，会超过 axios 客户端超时（曾用 300000ms）。
 * 按固定 chunk 串行调用 batch-resolve，由调用方汇总计数并展示进度。
 */

/**
 * 每批告警 ID 数量。
 * 单批 100 + AI 并发 10 时墙钟常达数分钟，易被中间层（旧 axios / 代理）掐断；
 * 取 25，使单次 HTTP 更快结束；axios 仍用 timeout:0 作安全网。
 */
export const DRIFT_BATCH_RESOLVE_CHUNK_SIZE = 25

/** 将告警 ID 列表切成固定大小的批次（末批可不足 chunkSize） */
export function chunkAlertIds(
  ids: number[],
  chunkSize: number = DRIFT_BATCH_RESOLVE_CHUNK_SIZE,
): number[][] {
  const size = Math.max(1, Math.floor(Number(chunkSize) || DRIFT_BATCH_RESOLVE_CHUNK_SIZE))
  const list = Array.isArray(ids) ? ids.filter((id) => Number.isFinite(id)) : []
  if (list.length === 0) return []
  const chunks: number[][] = []
  for (let i = 0; i < list.length; i += size) {
    chunks.push(list.slice(i, i + size))
  }
  return chunks
}

export interface DriftBatchResolveCounts {
  processed_count: number
  failed_count: number
  skipped_count: number
  ai_completed_count: number
  physical_completed_count: number
}

/** 累加各批 batch-resolve 响应计数 */
export function aggregateDriftBatchCounts(
  parts: Array<Partial<DriftBatchResolveCounts> | null | undefined>,
): DriftBatchResolveCounts {
  const out: DriftBatchResolveCounts = {
    processed_count: 0,
    failed_count: 0,
    skipped_count: 0,
    ai_completed_count: 0,
    physical_completed_count: 0,
  }
  for (const part of parts) {
    if (!part) continue
    out.processed_count += Number(part.processed_count) || 0
    out.failed_count += Number(part.failed_count) || 0
    out.skipped_count += Number(part.skipped_count) || 0
    out.ai_completed_count += Number(part.ai_completed_count) || 0
    out.physical_completed_count += Number(part.physical_completed_count) || 0
  }
  return out
}

/** 根据汇总计数拼用户可见结果文案 */
export function formatDriftBatchResolveMessage(
  totals: DriftBatchResolveCounts,
  action: string,
): string {
  if (action === 'add_column') {
    const details: string[] = []
    if (totals.ai_completed_count) {
      details.push(`${totals.ai_completed_count} 项由 AI 自动生成中文名与描述`)
    }
    if (totals.physical_completed_count) {
      details.push(`${totals.physical_completed_count} 项采用物理库注释`)
    }
    const detailStr = details.length
      ? `（${details.join('，')}，已自动同步向量知识库）`
      : totals.processed_count > 0
        ? '（已自动同步向量知识库）'
        : ''
    let message = totals.failed_count
      ? `成功批量录入 ${totals.processed_count} 项字段${detailStr}，${totals.failed_count} 项录入失败`
      : `成功批量录入 ${totals.processed_count} 项字段${detailStr}`
    if (totals.skipped_count) {
      message += `，${totals.skipped_count} 项已跳过`
    }
    return message
  }
  let message = totals.failed_count
    ? `成功批量处置 ${totals.processed_count} 项告警，${totals.failed_count} 项处置失败`
    : `成功批量处置 ${totals.processed_count} 项告警（已自动同步向量知识库）`
  if (totals.skipped_count) {
    message += `，${totals.skipped_count} 项因物理库无有效备注已跳过`
  }
  return message
}
