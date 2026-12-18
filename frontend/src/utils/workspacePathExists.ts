/**
 * 消息候选文件路径的后端存在性批量校验器（带微批合并与分会话 TTL 缓存）。
 *
 * 为什么需要独立合批层：
 * 历史会话一次展开可能有 20~50 条 `MessageRenderer` 同时挂载。如果每条消息各自发请求，
 * 切换会话会瞬间打出一串 `/api/v1/chat/fs/check-exists`。这里把同一 `conversationId`
 * 下短窗口（40ms）内提交的候选路径自动合并成 1 次 POST 请求，并缓存结果：
 * - 命中缓存的路径可直接同步读取，切回历史消息零闪烁、零重复请求；
 * - 后端单次上限 100 条，超限时自动分片；
 * - 请求显式携带 `X-Ignore-Auth-Redirect: 1` 与短超时，防止 401 探测误触全局跳转；
 * - 区分「后端正常返回不存在（8s 负缓存）」与「网络/鉴权临时异常（1.5s 短冷却）」。
 * - 清缓存时同步取消尚未发出的 pending 批次，避免清后旧路径请求继续发出并回写。
 */
import axios from '@/utils/axios';

const CHECK_EXISTS_ENDPOINT = '/api/v1/chat/fs/check-exists';
const MAX_BATCH_SIZE = 100;
const BATCH_WINDOW_MS = 40;
const CHECK_EXISTS_TIMEOUT_MS = 10_000;
/** 确认存在的文件缓存 60s；不存在的路径缓存 8s；网络/HTTP 异常仅短冷却 1.5s。 */
const EXISTS_TRUE_TTL_MS = 60_000;
const EXISTS_FALSE_TTL_MS = 8_000;
const ERROR_COOLDOWN_TTL_MS = 1_500;
const MAX_CACHE_ENTRIES_PER_BUCKET = 500;
const MAX_CONVERSATION_BUCKETS = 100;

interface CacheEntry {
  exists: boolean;
  expiresAt: number;
  seq: number;
  /** 该条缓存是否来自网络/服务异常（而非后端明确判定不存在）。 */
  failed?: boolean;
}

interface PendingBatch {
  paths: Set<string>;
  waiters: Array<{
    paths: string[];
    resolve: (result: Record<string, boolean | undefined>) => void;
  }>;
  timer: ReturnType<typeof setTimeout> | null;
}

interface ChunkResult {
  ok: boolean;
  map: Record<string, boolean>;
}

export interface CheckWorkspacePathsOptions {
  /** 为 true 时跳过本地 `false` 负缓存，重新向后端确认（例如流式回复刚结束时复查新落盘文件）。 */
  bypassNegativeCache?: boolean;
}

const cacheByConversation = new Map<string, Map<string, CacheEntry>>();
const inFlightByKey = new Map<string, Promise<boolean>>();
const pendingBatches = new Map<string, PendingBatch>();
/** 清缓存版本号：防止 `clearWorkspacePathExistsCache` 前已发出的在途响应回写陈旧缓存。 */
let cacheEpoch = 0;
/** 单调请求序号：防止较早发出、较晚返回的旧响应覆盖较晚发出、较早返回的新缓存。 */
let nextRequestSeq = 0;

const normalizeConvKey = (conversationId?: string | null): string =>
  String(conversationId || '').trim();

const getBucket = (convKey: string): Map<string, CacheEntry> => {
  let bucket = cacheByConversation.get(convKey);
  if (bucket) {
    // LRU 刷新：将最近使用的桶移到 Map 尾部
    cacheByConversation.delete(convKey);
    cacheByConversation.set(convKey, bucket);
    return bucket;
  }
  while (cacheByConversation.size >= MAX_CONVERSATION_BUCKETS) {
    const oldestKey = cacheByConversation.keys().next().value;
    if (oldestKey === undefined) break;
    cacheByConversation.delete(oldestKey);
  }
  bucket = new Map<string, CacheEntry>();
  cacheByConversation.set(convKey, bucket);
  return bucket;
};

const writeCache = (
  convKey: string,
  path: string,
  exists: boolean,
  ttlMs: number,
  now: number,
  seq: number,
  failed: boolean = false,
): void => {
  const bucket = getBucket(convKey);
  const prev = bucket.get(path);
  if (prev && prev.expiresAt > now && prev.seq > seq) {
    return;
  }
  if (bucket.size >= MAX_CACHE_ENTRIES_PER_BUCKET && !bucket.has(path)) {
    for (const [k, entry] of bucket.entries()) {
      if (entry.expiresAt <= now) bucket.delete(k);
    }
    if (bucket.size >= MAX_CACHE_ENTRIES_PER_BUCKET) {
      bucket.clear();
    }
  }
  bucket.set(path, {
    exists,
    expiresAt: now + ttlMs,
    seq,
    failed,
  });
};

/** 同步读取单条路径的未过期缓存；未命中返回 `undefined`。 */
export const getCachedWorkspacePathExists = (
  path: string,
  conversationId?: string | null,
  now: number = Date.now(),
): boolean | undefined => {
  const bucket = cacheByConversation.get(normalizeConvKey(conversationId));
  if (!bucket) return undefined;
  const entry = bucket.get(path);
  if (!entry) return undefined;
  if (entry.expiresAt <= now) {
    bucket.delete(path);
    return undefined;
  }
  return entry.exists;
};

/**
 * 该路径最近一次校验是否因网络/服务异常失败（而不是后端明确判定「不存在」）。
 *
 * 用于避免一次超时/401 抖动把此前已确认存在、已经显示的 `[打开]` 按钮误删；
 * 负缓存与异常短冷却在读取方看起来都是 `false`，必须靠这个标记区分。
 */
export const isWorkspacePathCheckFailed = (
  path: string,
  conversationId?: string | null,
  now: number = Date.now(),
): boolean => {
  const bucket = cacheByConversation.get(normalizeConvKey(conversationId));
  const entry = bucket?.get(path);
  return Boolean(entry && entry.failed && entry.expiresAt > now);
};

const requestChunk = async (
  paths: string[],
  convKey: string,
): Promise<ChunkResult> => {
  const fallback: Record<string, boolean> = {};
  for (const p of paths) fallback[p] = false;
  if (!paths.length) return { ok: true, map: fallback };

  try {
    const payload: { paths: string[]; conversation_id?: string } = { paths };
    if (convKey) payload.conversation_id = convKey;
    const response = await axios.post(CHECK_EXISTS_ENDPOINT, payload, {
      timeout: CHECK_EXISTS_TIMEOUT_MS,
      headers: {
        'X-Ignore-Auth-Redirect': '1',
      },
    });
    const existsMap = response?.data?.data?.exists;
    if (!existsMap || typeof existsMap !== 'object') {
      return { ok: false, map: fallback };
    }
    const result: Record<string, boolean> = {};
    for (const p of paths) {
      result[p] = existsMap[p] === true;
    }
    return { ok: true, map: result };
  } catch {
    return { ok: false, map: fallback };
  }
};

const flushBatch = (convKey: string): void => {
  const batch = pendingBatches.get(convKey);
  if (!batch) return;
  pendingBatches.delete(convKey);
  if (batch.timer) {
    clearTimeout(batch.timer);
    batch.timer = null;
  }

  const allPaths = Array.from(batch.paths);
  if (!allPaths.length) {
    for (const waiter of batch.waiters) waiter.resolve({});
    return;
  }

  const chunks: string[][] = [];
  for (let i = 0; i < allPaths.length; i += MAX_BATCH_SIZE) {
    chunks.push(allPaths.slice(i, i + MAX_BATCH_SIZE));
  }

  const requestEpoch = cacheEpoch;
  const requestSeq = ++nextRequestSeq;
  const batchPromise = Promise.all(chunks.map((chunk) => requestChunk(chunk, convKey))).then(
    (chunkResults) => {
      const merged: Record<string, boolean> = {};
      const now = Date.now();
      for (const chunkRes of chunkResults) {
        for (const [p, exists] of Object.entries(chunkRes.map)) {
          merged[p] = exists;
          if (requestEpoch === cacheEpoch) {
            const ttlMs = chunkRes.ok
              ? (exists ? EXISTS_TRUE_TTL_MS : EXISTS_FALSE_TTL_MS)
              : ERROR_COOLDOWN_TTL_MS;
            writeCache(convKey, p, exists, ttlMs, now, requestSeq, !chunkRes.ok);
          }
        }
      }
      return merged;
    },
  );

  for (const p of allPaths) {
    const flightKey = `${convKey}\u0000${p}`;
    const singlePromise = batchPromise
      .then((merged) => merged[p] === true)
      .finally(() => {
        if (inFlightByKey.get(flightKey) === singlePromise) {
          inFlightByKey.delete(flightKey);
        }
      });
    inFlightByKey.set(flightKey, singlePromise);
  }

  void batchPromise.then((merged) => {
    for (const waiter of batch.waiters) {
      const subset: Record<string, boolean> = {};
      for (const p of waiter.paths) {
        subset[p] = merged[p] === true;
      }
      waiter.resolve(subset);
    }
  });
};

/**
 * 批量校验一组候选文件路径在当前会话/工作区中是否真实存在且可打开。
 *
 * 自动复用缓存与在途请求，并对短窗口内来自多个消息组件的请求做合批。
 */
export const checkWorkspacePathsExist = async (
  paths: readonly string[],
  conversationId?: string | null,
  options?: CheckWorkspacePathsOptions,
): Promise<Record<string, boolean | undefined>> => {
  const convKey = normalizeConvKey(conversationId);
  const bypassNegativeCache = options?.bypassNegativeCache === true;
  const uniquePaths = Array.from(
    new Set(paths.map((p) => String(p || '').trim()).filter(Boolean)),
  );
  if (!uniquePaths.length) return {};

  const now = Date.now();
  const result: Record<string, boolean | undefined> = {};
  const inFlightWaiters: Array<{ path: string; promise: Promise<boolean> }> = [];
  const toSchedule: string[] = [];

  for (const path of uniquePaths) {
    const cached = getCachedWorkspacePathExists(path, convKey, now);
    if (cached !== undefined && (cached === true || !bypassNegativeCache)) {
      result[path] = cached;
      continue;
    }
    const flightKey = `${convKey}\u0000${path}`;
    const existingFlight = bypassNegativeCache ? undefined : inFlightByKey.get(flightKey);
    if (existingFlight) {
      inFlightWaiters.push({ path, promise: existingFlight });
      continue;
    }
    toSchedule.push(path);
  }

  const pendingPromises: Array<Promise<void>> = [];

  if (inFlightWaiters.length) {
    pendingPromises.push(
      Promise.all(
        inFlightWaiters.map(async ({ path, promise }) => {
          result[path] = await promise;
        }),
      ).then(() => undefined),
    );
  }

  if (toSchedule.length) {
    pendingPromises.push(
      new Promise<void>((resolve) => {
        let batch = pendingBatches.get(convKey);
        if (!batch) {
          batch = { paths: new Set<string>(), waiters: [], timer: null };
          pendingBatches.set(convKey, batch);
        }
        for (const path of toSchedule) batch.paths.add(path);
        batch.waiters.push({
          paths: toSchedule,
          resolve: (subset) => {
            for (const path of toSchedule) {
              // 保留 undefined：清缓存取消 pending 批次时代表「状态未知」，不能当作不存在删除按钮
              result[path] = subset[path];
            }
            resolve();
          },
        });
        if (!batch.timer) {
          batch.timer = setTimeout(() => flushBatch(convKey), BATCH_WINDOW_MS);
        }
      }),
    );
  }

  if (pendingPromises.length) {
    await Promise.all(pendingPromises);
  }
  return result;
};

/** 清空存在性缓存（指定 conversationId 时仅清该会话桶，不传则全清并切断在途复用）。 */
export const clearWorkspacePathExistsCache = (conversationId?: string | null): void => {
  cacheEpoch += 1;
  const cancelPendingBatch = (key: string, batch: PendingBatch): void => {
    if (batch.timer) {
      clearTimeout(batch.timer);
      batch.timer = null;
    }
    pendingBatches.delete(key);
    // 用空映射结束等待者：对应路径被视为「状态未知」，且清后不会再发旧批次请求
    for (const waiter of batch.waiters) waiter.resolve({});
  };
  if (conversationId === undefined) {
    for (const [key, batch] of Array.from(pendingBatches.entries())) {
      cancelPendingBatch(key, batch);
    }
    cacheByConversation.clear();
    inFlightByKey.clear();
    return;
  }
  const convKey = normalizeConvKey(conversationId);
  const pending = pendingBatches.get(convKey);
  if (pending) cancelPendingBatch(convKey, pending);
  cacheByConversation.delete(convKey);
  const keyPrefix = `${convKey}\u0000`;
  for (const flightKey of Array.from(inFlightByKey.keys())) {
    if (flightKey.startsWith(keyPrefix)) {
      inFlightByKey.delete(flightKey);
    }
  }
};
