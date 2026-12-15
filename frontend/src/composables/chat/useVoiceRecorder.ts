import { computed, onMounted, onUnmounted, ref } from "vue";
import axios from "@/utils/axios";
import { needsWavTranscode, transcodeToWav } from "@/utils/audioTranscode";
import {
  describeVoiceUnavailable,
  detectVoiceUnavailableReason,
  type VoiceUnavailableReason,
} from "@/utils/voiceAvailability";

export { describeVoiceUnavailable, detectVoiceUnavailableReason };
export type { VoiceUnavailableReason };

export type VoiceStatus = "idle" | "recording" | "transcribing";

/** 单次录音最长秒数（到期自动停止并转写，防止音频过大） */
export const MAX_VOICE_RECORDING_SECONDS = 120;

const WAVEFORM_BAR_COUNT = 20;

function pickSupportedMimeType(): { mimeType: string; ext: string } {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return { mimeType: "", ext: "webm" };
  }
  const candidates: Array<{ mimeType: string; ext: string }> = [
    { mimeType: "audio/webm;codecs=opus", ext: "webm" },
    { mimeType: "audio/webm", ext: "webm" },
    { mimeType: "audio/mp4", ext: "m4a" },
    { mimeType: "audio/ogg;codecs=opus", ext: "ogg" },
  ];
  for (const item of candidates) {
    if (MediaRecorder.isTypeSupported(item.mimeType)) {
      return item;
    }
  }
  return { mimeType: "", ext: "webm" };
}

function resolveExtFromMime(mimeType: string, fallback = "webm"): string {
  const base = ((mimeType || "").split(";")[0] ?? "").trim().toLowerCase();
  if (base.includes("mp4") || base.includes("m4a")) return "m4a";
  if (base.includes("ogg")) return "ogg";
  if (base.includes("wav")) return "wav";
  if (base.includes("mpeg") || base.includes("mp3")) return "mp3";
  if (base.includes("webm")) return "webm";
  return fallback;
}

function formatDuration(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const m = String(Math.floor(safe / 60)).padStart(2, "0");
  const s = String(safe % 60).padStart(2, "0");
  return `${m}:${s}`;
}

export function useVoiceRecorder(options: {
  onTranscribed: (text: string) => void;
  onNotice?: (message: string, type?: "info" | "success" | "warning" | "error") => void;
  /** 是否在语音不可用时向界面展示服务端配置诊断原因（默认仅管理员可见，避免打扰普通聊天用户） */
  showServerStatusReason?: () => boolean;
}) {
  const voiceEnabled = ref(false);
  const voiceModelName = ref<string | null>(null);
  const voiceStatus = ref<VoiceStatus>("idle");
  const recordingSeconds = ref(0);
  const voiceError = ref("");
  const waveformLevels = ref<number[]>(Array(WAVEFORM_BAR_COUNT).fill(4));
  // 浏览器环境是否具备录音条件；按钮置灰与点击兜底共用这一份结论。
  const voiceUnavailableReason = ref<VoiceUnavailableReason>("");

  const formattedDuration = computed(() => formatDuration(recordingSeconds.value));
  const isRecording = computed(() => voiceStatus.value === "recording");
  const isTranscribing = computed(() => voiceStatus.value === "transcribing");
  const voiceSupported = computed(() => !voiceUnavailableReason.value);
  const voiceUnavailableHint = computed(() =>
    describeVoiceUnavailable(voiceUnavailableReason.value),
  );

  let mediaStream: MediaStream | null = null;
  let mediaRecorder: MediaRecorder | null = null;
  let activeMimeType = "audio/webm";
  let activeFileExt = "webm";
  let timerHandle: ReturnType<typeof setInterval> | null = null;
  let waveHandle: ReturnType<typeof setInterval> | null = null;
  let audioContext: AudioContext | null = null;
  let analyserNode: AnalyserNode | null = null;
  let abortController: AbortController | null = null;
  let discardOnStop = false;
  let isDisposed = false;
  let isRequestingPermission = false;
  let isStoppingForTranscribe = false;
  /**
   * 一次录音/转写会话的代次。取消转写或开始新录音都会推进它，
   * 旧请求随后返回时不得再改当前会话的录音状态或回填文本。
   */
  let voiceSessionToken = 0;
  /** `/api/v1/audio/status` 探测请求序号：防止旧响应晚到覆盖新身份/新状态。 */
  let statusRequestSeq = 0;
  let serverVoiceError = "";
  let unavailableVoiceError = "";

  const clearError = () => {
    voiceError.value = "";
  };

  const closeAudioContextSafely = (ctx: AudioContext | null) => {
    if (!ctx) return;
    try {
      const closing = ctx.close();
      if (closing && typeof closing.catch === "function") {
        void closing.catch(() => {});
      }
    } catch {
      // 忽略关闭异常
    }
  };

  const stopMediaStream = (stream: MediaStream | null) => {
    if (!stream) return;
    for (const track of stream.getTracks()) {
      try {
        track.stop();
      } catch {
        // 忽略停止异常
      }
    }
  };

  const cleanupMediaResources = () => {
    if (timerHandle) {
      clearInterval(timerHandle);
      timerHandle = null;
    }
    if (waveHandle) {
      clearInterval(waveHandle);
      waveHandle = null;
    }
    if (audioContext) {
      closeAudioContextSafely(audioContext);
      audioContext = null;
      analyserNode = null;
    }
    if (mediaStream) {
      stopMediaStream(mediaStream);
      mediaStream = null;
    }
    mediaRecorder = null;
    isStoppingForTranscribe = false;
    waveformLevels.value = Array(WAVEFORM_BAR_COUNT).fill(4);
  };

  const isCurrentVoiceSession = (sessionToken: number) =>
    sessionToken === voiceSessionToken && !isDisposed;

  const clearServerVoiceError = () => {
    if (serverVoiceError && voiceError.value === serverVoiceError) {
      voiceError.value = "";
    }
    serverVoiceError = "";
  };

  const clearUnavailableVoiceError = () => {
    if (unavailableVoiceError && voiceError.value === unavailableVoiceError) {
      voiceError.value = "";
    }
    unavailableVoiceError = "";
  };

  const resetVoiceState = () => {
    // 身份切换或登出时递增探测序号并复位状态，防止旧响应晚到或旧身份提示残留
    statusRequestSeq += 1;
    cancelRecording();
    voiceEnabled.value = false;
    voiceModelName.value = null;
    clearServerVoiceError();
    clearUnavailableVoiceError();
    voiceError.value = "";
  };

  const refreshVoiceStatus = async () => {
    const reqSeq = ++statusRequestSeq;
    voiceUnavailableReason.value = detectVoiceUnavailableReason();
    try {
      const res = await axios.get("/api/v1/audio/status");
      if (reqSeq !== statusRequestSeq || isDisposed) return;
      voiceEnabled.value = Boolean(res.data?.enabled);
      voiceModelName.value = res.data?.model_name ? String(res.data.model_name) : null;
      const serverReason = res.data?.reason ? String(res.data.reason) : "";
      const canShowServerReason = options.showServerStatusReason
        ? options.showServerStatusReason()
        : true;
      if (!voiceEnabled.value && serverReason && canShowServerReason) {
        // 服务端原因变化时覆盖旧原因；用户手动写了别的错误时不抢提示。
        if (!voiceError.value || voiceError.value === serverVoiceError) {
          voiceError.value = serverReason;
        }
        serverVoiceError = serverReason;
      } else {
        clearServerVoiceError();
      }
    } catch {
      if (reqSeq !== statusRequestSeq || isDisposed) return;
      voiceEnabled.value = false;
      voiceModelName.value = null;
      clearServerVoiceError();
    }
    if (reqSeq !== statusRequestSeq || isDisposed) return;
    if (!voiceEnabled.value || !voiceUnavailableReason.value || unavailableVoiceError !== voiceUnavailableHint.value) {
      clearUnavailableVoiceError();
    }
    // 已经配好语音模型、但当前浏览器用不了时，进来就把原因说清楚：
    // 按钮是灰的却不解释，用户只会以为平台坏了。
    if (voiceEnabled.value && voiceUnavailableReason.value && !voiceError.value) {
      unavailableVoiceError = voiceUnavailableHint.value;
      voiceError.value = unavailableVoiceError;
    }
  };

  const startWaveformSampling = (stream: MediaStream) => {
    try {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (AudioCtx) {
        audioContext = new AudioCtx();
        const source = audioContext.createMediaStreamSource(stream);
        analyserNode = audioContext.createAnalyser();
        analyserNode.fftSize = 64;
        source.connect(analyserNode);
      }
    } catch {
      closeAudioContextSafely(audioContext);
      audioContext = null;
      analyserNode = null;
    }

    const freqData = analyserNode ? new Uint8Array(analyserNode.frequencyBinCount) : null;
    waveHandle = setInterval(() => {
      if (analyserNode && freqData) {
        analyserNode.getByteFrequencyData(freqData);
        const next: number[] = [];
        for (let i = 0; i < WAVEFORM_BAR_COUNT; i++) {
          const binIndex = Math.min(
            freqData.length - 1,
            Math.floor((i / WAVEFORM_BAR_COUNT) * Math.min(freqData.length, 24)),
          );
          const raw = freqData[binIndex] ?? 0;
          const height = Math.max(4, Math.min(20, Math.round(4 + (raw / 255) * 16)));
          next.push(height);
        }
        waveformLevels.value = next;
      } else {
        waveformLevels.value = Array.from({ length: WAVEFORM_BAR_COUNT }, (_, idx) => {
          const centerWeight = 1 - Math.abs(idx - WAVEFORM_BAR_COUNT / 2) / (WAVEFORM_BAR_COUNT / 2);
          return Math.round(4 + (Math.random() * 10 + 2) * (0.45 + centerWeight * 0.55));
        });
      }
    }, 100);
  };

  /**
   * 组装要上传的文件：浏览器默认录出的 webm 先转 16kHz 单声道 WAV，其余格式原样直传。
   *
   * 转码失败不阻断录音——退回原格式继续上传（老行为），让上游错误照常暴露，
   * 总比把用户刚说的一段话直接丢掉好。
   */
  const prepareUploadPayload = async (
    blob: Blob,
  ): Promise<{ blob: Blob; filename: string }> => {
    const stamp = Date.now();
    const mime = blob.type || activeMimeType || "audio/webm";
    if (!needsWavTranscode(mime)) {
      return { blob, filename: `voice-${stamp}.${activeFileExt}` };
    }
    try {
      const wav = await transcodeToWav(blob);
      return { blob: wav, filename: `voice-${stamp}.wav` };
    } catch (err) {
      console.warn("[voice] webm → WAV 转码失败，回退原始格式上传", err);
      return { blob, filename: `voice-${stamp}.${activeFileExt}` };
    }
  };

  const uploadAndTranscribe = async (blob: Blob, sessionToken: number) => {
    if (!isCurrentVoiceSession(sessionToken)) return;
    voiceStatus.value = "transcribing";
    // 用局部引用而非直接读模块级变量：取消时 cancelRecording 会把 abortController 置空
    const controller = new AbortController();
    abortController = controller;
    try {
      const upload = await prepareUploadPayload(blob);
      // 转码期间用户可能已经取消/切会话，这时不必再发请求
      if (!isCurrentVoiceSession(sessionToken) || controller.signal.aborted) return;

      const formData = new FormData();
      formData.append("file", upload.blob, upload.filename);

      const res = await axios.post("/api/v1/audio/transcribe", formData, {
        signal: controller.signal,
        timeout: 65000,
      });
      if (!isCurrentVoiceSession(sessionToken) || controller.signal.aborted) return;
      const text = String(res.data?.text ?? "").trim();
      if (!text) {
        voiceError.value = "未识别到清晰人声，请靠近麦克风重试。";
        return;
      }
      options.onTranscribed(text);
    } catch (err: unknown) {
      if (!isCurrentVoiceSession(sessionToken)) return;
      if (
        err &&
        typeof err === "object" &&
        ((err as { code?: string }).code === "ERR_CANCELED" ||
          (err as { name?: string }).name === "CanceledError")
      ) {
        return;
      }
      const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string };
      const detail =
        axiosErr?.response?.data?.detail ||
        axiosErr?.message ||
        "语音转文字失败，请稍后重试";
      voiceError.value = String(detail);
      options.onNotice?.(String(detail), "error");
    } finally {
      if (abortController === controller) abortController = null;
      // 只有当前会话才能把状态改回 idle：旧请求晚到不能打掉新录音/新转写。
      if (isCurrentVoiceSession(sessionToken)) voiceStatus.value = "idle";
    }
  };

  const startRecording = async () => {
    if (!voiceEnabled.value || voiceStatus.value !== "idle" || isRequestingPermission) return;
    clearError();

    const unavailable = detectVoiceUnavailableReason();
    voiceUnavailableReason.value = unavailable;
    if (unavailable) {
      voiceError.value = voiceUnavailableHint.value;
      return;
    }
    const sessionToken = ++voiceSessionToken;

    isRequestingPermission = true;
    let pendingStream: MediaStream | null = null;
    try {
      pendingStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      // 等待授权期间可能已卸载、切会话或换身份：本次启动作废，立即释放音轨
      if (!isCurrentVoiceSession(sessionToken)) {
        stopMediaStream(pendingStream);
        return;
      }
      mediaStream = pendingStream;
    } catch (err: unknown) {
      if (!isCurrentVoiceSession(sessionToken)) {
        stopMediaStream(pendingStream);
        return;
      }
      const errName = (err as { name?: string })?.name || "";
      if (errName === "NotAllowedError" || errName === "PermissionDeniedError") {
        voiceError.value = "未获得麦克风权限：请在浏览器地址栏左侧允许访问麦克风后重试。";
      } else if (errName === "NotFoundError" || errName === "DevicesNotFoundError") {
        voiceError.value = "未检测到可用麦克风设备，请检查系统音频输入设置。";
      } else {
        voiceError.value = "无法启动麦克风，请检查浏览器权限与设备占用情况。";
      }
      cleanupMediaResources();
      return;
    } finally {
      // 只有当前授权请求才能清占位：旧请求不能把新请求的占位清掉。
      if (sessionToken === voiceSessionToken) isRequestingPermission = false;
    }

    const picked = pickSupportedMimeType();
    activeMimeType = picked.mimeType || "audio/webm";
    activeFileExt = picked.ext || "webm";
    discardOnStop = false;
    const sessionChunks: Blob[] = [];

    try {
      mediaRecorder = picked.mimeType
        ? new MediaRecorder(mediaStream, { mimeType: picked.mimeType })
        : new MediaRecorder(mediaStream);
    } catch {
      try {
        mediaRecorder = new MediaRecorder(mediaStream);
      } catch {
        cleanupMediaResources();
        voiceError.value = "当前浏览器无法初始化录音器，请检查音频设备或更换浏览器后重试。";
        return;
      }
    }

    const recorder = mediaRecorder as MediaRecorder;

    recorder.ondataavailable = (event: BlobEvent) => {
      if (event.data && event.data.size > 0) {
        sessionChunks.push(event.data);
      }
    };

    recorder.onerror = () => {
      if (!isCurrentVoiceSession(sessionToken)) return;
      voiceSessionToken += 1;
      cleanupMediaResources();
      voiceStatus.value = "idle";
      voiceError.value = "录音过程中断，请检查麦克风设备后重试。";
    };

    recorder.onstop = () => {
      // 旧录制的 stop 事件可能晚于新会话到达：不得清理新录制的音轨或改新状态。
      if (!isCurrentVoiceSession(sessionToken)) return;
      const shouldDiscard = discardOnStop || isDisposed;
      const chunks = sessionChunks;
      const rawMime = recorder.mimeType || activeMimeType || "audio/webm";
      const cleanMime = (rawMime.split(";")[0] ?? "").trim() || "audio/webm";
      activeFileExt = resolveExtFromMime(cleanMime, activeFileExt);
      cleanupMediaResources();

      if (shouldDiscard) {
        voiceStatus.value = "idle";
        return;
      }

      const blob = new Blob(chunks, { type: cleanMime });
      if (blob.size < 256) {
        voiceStatus.value = "idle";
        voiceError.value = "录音内容过短，请重试。";
        return;
      }
      void uploadAndTranscribe(blob, sessionToken);
    };

    voiceStatus.value = "recording";
    recordingSeconds.value = 0;
    try {
      mediaRecorder.start(250);
    } catch {
      cleanupMediaResources();
      voiceStatus.value = "idle";
      voiceError.value = "当前浏览器无法开始录音，请检查音频设备或更换浏览器后重试。";
      return;
    }
    startWaveformSampling(mediaStream);

    timerHandle = setInterval(() => {
      if (!isCurrentVoiceSession(sessionToken)) {
        if (timerHandle) {
          clearInterval(timerHandle);
          timerHandle = null;
        }
        return;
      }
      recordingSeconds.value += 1;
      if (recordingSeconds.value >= MAX_VOICE_RECORDING_SECONDS) {
        if (timerHandle) {
          clearInterval(timerHandle);
          timerHandle = null;
        }
        // 已取消的录音不要弹“正在自动转写”，其中 onstop 会按取消丢弃。
        if (discardOnStop) return;
        options.onNotice?.("已达单次最长录制时长，正在自动转写…", "info");
        finishRecording();
      }
    }, 1000);
  };

  const finishRecording = () => {
    if (voiceStatus.value !== "recording" || !mediaRecorder || isStoppingForTranscribe) return;
    if (timerHandle) {
      clearInterval(timerHandle);
      timerHandle = null;
    }
    if (mediaRecorder.state === "inactive") {
      // 录音器已意外进入 inactive（如设备拔出但未触发 onstop），直接释放资源防止 UI 卡死
      voiceSessionToken += 1;
      cleanupMediaResources();
      voiceStatus.value = "idle";
      voiceError.value = "录音已中断，请检查麦克风设备后重试。";
      return;
    }
    isStoppingForTranscribe = true;
    try {
      mediaRecorder.stop();
    } catch {
      voiceSessionToken += 1;
      cleanupMediaResources();
      voiceStatus.value = "idle";
      voiceError.value = "无法结束当前录音，请检查麦克风设备后重试。";
    }
  };

  const cancelRecording = () => {
    if (isRequestingPermission) {
      // 麦克风授权还没返回：推进代次，让 getUserMedia 返回后放弃本次启动。
      voiceSessionToken += 1;
      isRequestingPermission = false;
      return;
    }
    if (voiceStatus.value === "recording") {
      // 立即推进代次并释放资源/复位 idle：避免等待异步 onstop 期间计时器继续走、
      // UI 卡在录音态，或 stop() 抛异常导致状态永久卡死。
      voiceSessionToken += 1;
      discardOnStop = true;
      const recorder = mediaRecorder;
      if (recorder && recorder.state !== "inactive") {
        try {
          recorder.stop();
        } catch {
          // 忽略取消停止异常（如设备被系统抢占导致 InvalidStateError）
        }
      }
      cleanupMediaResources();
      voiceStatus.value = "idle";
      return;
    }
    if (voiceStatus.value === "transcribing") {
      voiceSessionToken += 1;
      abortController?.abort();
      abortController = null;
      voiceStatus.value = "idle";
    }
  };

  onMounted(() => {
    void refreshVoiceStatus();
  });

  onUnmounted(() => {
    isDisposed = true;
    voiceSessionToken += 1;
    discardOnStop = true;
    abortController?.abort();
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
      try {
        mediaRecorder.stop();
      } catch {
        // 忽略卸载停止异常
      }
    }
    cleanupMediaResources();
  });

  return {
    voiceEnabled,
    voiceModelName,
    voiceStatus,
    isRecording,
    isTranscribing,
    voiceSupported,
    voiceUnavailableReason,
    voiceUnavailableHint,
    recordingSeconds,
    formattedDuration,
    waveformLevels,
    voiceError,
    clearError,
    resetVoiceState,
    refreshVoiceStatus,
    startRecording,
    finishRecording,
    cancelRecording,
  };
}
