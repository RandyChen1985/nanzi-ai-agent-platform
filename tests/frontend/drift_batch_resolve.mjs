/**
 * Mirrors frontend/src/utils/driftBatchResolve.ts for node behavioral checks.
 * Keep chunk size / aggregation semantics in sync with the TS source.
 */

export const DRIFT_BATCH_RESOLVE_CHUNK_SIZE = 25

export function chunkAlertIds(ids, chunkSize = DRIFT_BATCH_RESOLVE_CHUNK_SIZE) {
  const size = Math.max(1, Math.floor(Number(chunkSize) || DRIFT_BATCH_RESOLVE_CHUNK_SIZE))
  const list = Array.isArray(ids) ? ids.filter((id) => Number.isFinite(id)) : []
  if (list.length === 0) return []
  const chunks = []
  for (let i = 0; i < list.length; i += size) {
    chunks.push(list.slice(i, i + size))
  }
  return chunks
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg)
}

const ids = Array.from({ length: 1098 }, (_, i) => i + 1)
const chunks = chunkAlertIds(ids)
assert(DRIFT_BATCH_RESOLVE_CHUNK_SIZE === 25, 'chunk size')
assert(chunks.length === 44, `ceil(1098/25)=44, got ${chunks.length}`)
assert(chunks[0].length === 25, 'first chunk')
assert(chunks[43].length === 23, 'last chunk')
assert(chunkAlertIds([]).length === 0, 'empty')

console.log('drift_batch_resolve.mjs: ok')
