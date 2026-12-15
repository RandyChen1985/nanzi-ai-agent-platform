/**
 * 语音上传前的音频预处理：把浏览器默认录出的 webm 转成通用 WAV。
 *
 * 为什么需要：Chrome / Edge 的 `MediaRecorder` 默认产出 `audio/webm;codecs=opus`，
 * 而多数 OpenAI 兼容网关要按**时长**计费，处理音频时得先解析容器时长。webm 是 EBML
 * 容器，没有完整 EBML 解析器的网关会直接 500 —— 实测 yovole 的报错是
 * `count_token_failed: webm duration parsing requires full EBML parser`，同一份音频
 * 转成 wav / m4a 立刻 200。另外 `MediaRecorder` 录出的 webm 本身就不带 duration
 * 元数据（这也是 `blob.duration` 常为 `Infinity` 的原因），所以补不了头，只能转码。
 *
 * 转成 16kHz 单声道 PCM16 WAV：ASR 模型普遍按 16k 处理，体积也够小
 * （120s ≈ 3.8MB，远低于后端 25MB 上限）。
 */

/** 转码目标采样率：语音识别通用值。 */
export const TRANSCODE_TARGET_SAMPLE_RATE = 16000

/** WAV(PCM16) 固定头长度。 */
const WAV_HEADER_BYTES = 44

type AudioContextLike = typeof AudioContext
type OfflineAudioContextLike = typeof OfflineAudioContext

function audioContextCtor(): AudioContextLike | undefined {
  if (typeof window === 'undefined') return undefined
  const w = window as Window & {
    AudioContext?: AudioContextLike
    webkitAudioContext?: AudioContextLike
  }
  return w.AudioContext ?? w.webkitAudioContext
}

function offlineAudioContextCtor(): OfflineAudioContextLike | undefined {
  if (typeof window === 'undefined') return undefined
  const w = window as Window & {
    OfflineAudioContext?: OfflineAudioContextLike
    webkitOfflineAudioContext?: OfflineAudioContextLike
  }
  return w.OfflineAudioContext ?? w.webkitOfflineAudioContext
}

/** 该 MIME 是否需要转码成 WAV（webm 的容器时长上游解析不了）。 */
export function needsWavTranscode(mimeType: string | null | undefined): boolean {
  const base = (String(mimeType || '').split(';')[0] ?? '').trim().toLowerCase()
  return base.includes('webm')
}

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(offset + i, text.charCodeAt(i))
  }
}

/**
 * 单声道 Float32 采样（[-1, 1]）编码成 16-bit PCM WAV。
 *
 * 纯函数、不碰浏览器 API，便于在 node 里做行为测试。
 */
export function encodeWavFromFloat32(
  samples: Float32Array,
  sampleRate: number,
): Uint8Array<ArrayBuffer> {
  if (!Number.isFinite(sampleRate) || sampleRate <= 0) {
    throw new Error(`WAV 采样率非法：${sampleRate}`)
  }
  const bytesPerSample = 2
  const dataSize = samples.length * bytesPerSample
  const buffer = new ArrayBuffer(WAV_HEADER_BYTES + dataSize)
  const view = new DataView(buffer)

  writeAscii(view, 0, 'RIFF')
  view.setUint32(4, 36 + dataSize, true)
  writeAscii(view, 8, 'WAVE')
  writeAscii(view, 12, 'fmt ')
  view.setUint32(16, 16, true) // fmt 块长度
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // 单声道
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * bytesPerSample, true) // 字节率
  view.setUint16(32, bytesPerSample, true) // 块对齐
  view.setUint16(34, 16, true) // 位深
  writeAscii(view, 36, 'data')
  view.setUint32(40, dataSize, true)

  let offset = WAV_HEADER_BYTES
  for (let i = 0; i < samples.length; i += 1) {
    // 先夹紧再量化：超出 [-1,1] 的采样直接 setInt16 会回绕成反相爆音
    const clamped = Math.max(-1, Math.min(1, samples[i] ?? 0))
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true)
    offset += bytesPerSample
  }
  return new Uint8Array(buffer)
}

async function decodeAudioBufferCompat(ctx: AudioContext, raw: ArrayBuffer): Promise<AudioBuffer> {
  return await new Promise<AudioBuffer>((resolve, reject) => {
    let settled = false
    const onResolve = (buf: AudioBuffer) => {
      if (settled) return
      settled = true
      resolve(buf)
    }
    const onReject = (err: unknown) => {
      if (settled) return
      settled = true
      reject(err instanceof Error ? err : new Error(String(err || '音频解码失败')))
    }
    try {
      const maybePromise = ctx.decodeAudioData(raw, onResolve, onReject)
      if (maybePromise && typeof maybePromise.then === 'function') {
        maybePromise.then(onResolve, onReject)
      }
    } catch (err) {
      onReject(err)
    }
  })
}

async function renderOfflineAudioCompat(offline: OfflineAudioContext): Promise<AudioBuffer> {
  return await new Promise<AudioBuffer>((resolve, reject) => {
    let settled = false
    const onResolve = (buf: AudioBuffer) => {
      if (settled) return
      settled = true
      resolve(buf)
    }
    const onReject = (err: unknown) => {
      if (settled) return
      settled = true
      reject(err instanceof Error ? err : new Error(String(err || '音频重采样失败')))
    }
    offline.oncomplete = (event: OfflineAudioCompletionEvent) => {
      onResolve(event.renderedBuffer)
    }
    try {
      const maybePromise = offline.startRendering()
      if (maybePromise && typeof maybePromise.then === 'function') {
        maybePromise.then(onResolve, onReject)
      }
    } catch (err) {
      onReject(err)
    }
  })
}

/**
 * 把一段音频解码后重采样为 16kHz 单声道 WAV。
 *
 * 抛错让调用方决定降级（退回原格式上传），这里不吞异常。
 */
export async function transcodeToWav(blob: Blob): Promise<Blob> {
  const Ctx = audioContextCtor()
  const Offline = offlineAudioContextCtor()
  if (!Ctx || !Offline) {
    throw new Error('当前浏览器不支持音频转码（AudioContext 不可用）')
  }
  if (!blob || blob.size === 0) {
    throw new Error('原始音频为空，无法转码')
  }

  const raw = await blob.arrayBuffer()
  const ctx = new Ctx()
  let decoded: AudioBuffer
  try {
    // decodeAudioData 会 detach 传入的 ArrayBuffer，所以每次都要新的一份
    decoded = await decodeAudioBufferCompat(ctx, raw)
  } finally {
    try {
      const closing = ctx.close()
      if (closing && typeof closing.catch === 'function') {
        void closing.catch(() => {})
      }
    } catch {
      // 关闭失败不影响转码结果
    }
  }

  if (
    !decoded
    || decoded.length <= 0
    || !Number.isFinite(decoded.duration)
    || decoded.duration <= 0
  ) {
    throw new Error('解码后的音频为空，无法转码')
  }

  const sampleRate = TRANSCODE_TARGET_SAMPLE_RATE
  const totalFrames = Math.max(1, Math.ceil(decoded.duration * sampleRate))
  // 目标声道数写 1：OfflineAudioContext 会自动把立体声下混成单声道
  const offline = new Offline(1, totalFrames, sampleRate)
  const source = offline.createBufferSource()
  source.buffer = decoded
  source.connect(offline.destination)
  source.start(0)

  const rendered = await renderOfflineAudioCompat(offline)
  const pcm = rendered.getChannelData(0)
  return new Blob([encodeWavFromFloat32(pcm, sampleRate)], { type: 'audio/wav' })
}
