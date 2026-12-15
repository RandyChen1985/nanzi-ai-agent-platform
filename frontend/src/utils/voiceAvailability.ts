/**
 * 浏览器录音能力判定（语音输入入口共用）。
 *
 * 背景：`navigator.mediaDevices` 只在安全上下文里暴露，所以 `http://192.168.x.x`
 * 访问时页面根本拿不到麦克风 API。原实现把「环境不是 HTTPS」与「浏览器太旧」混成
 * 一句「无法访问麦克风」，用户无法判断该改访问方式还是换浏览器；这里拆成可枚举的
 * 原因，并让按钮置灰与点击兜底读同一份结论。
 */

export type VoiceUnavailableReason =
  | "insecure_context"
  | "unsupported_browser"
  | "no_media_recorder"
  | "";

/** 浏览器把 http://localhost / 127.0.0.1 / [::1] 也算安全上下文；
 * 个别环境 isSecureContext 判定有差异，按 hostname 再兜一层，避免误判成「浏览器不支持」。 */
const LOOPBACK_HOSTNAMES = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

function isLoopbackHost(hostname: string): boolean {
  return LOOPBACK_HOSTNAMES.has((hostname || "").toLowerCase());
}

/**
 * 录音能力的唯一判定入口。
 *
 * 判定顺序有讲究：先判安全上下文，再判 API 是否存在——否则 HTTP 环境会被误报成
 * 「浏览器不支持」，用户按错误方向去升级浏览器。
 */
export function detectVoiceUnavailableReason(): VoiceUnavailableReason {
  if (typeof window === "undefined" || typeof navigator === "undefined") {
    return "unsupported_browser";
  }
  if (!window.isSecureContext) {
    // 非 HTTPS 宿主页嵌入 http://localhost iframe 时，浏览器同样会置 isSecureContext=false
    // 并隐藏 mediaDevices；仅当 loopback 且 mediaDevices 实际可用时才放行，否则归因不安全上下文。
    if (!isLoopbackHost(window.location?.hostname || "") || !navigator.mediaDevices?.getUserMedia) {
      return "insecure_context";
    }
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    return "unsupported_browser";
  }
  if (typeof MediaRecorder === "undefined") {
    return "no_media_recorder";
  }
  return "";
}

/** 把不可用原因翻译成「下一步做什么」，而不是只说一句「无法访问麦克风」。 */
export function describeVoiceUnavailable(reason: VoiceUnavailableReason): string {
  if (reason === "insecure_context") {
    const origin = typeof window !== "undefined" ? window.location?.origin || "当前地址" : "当前地址";
    return `当前以 ${origin} 访问，浏览器只在 HTTPS 或 localhost 下开放麦克风。请改用 http://localhost 访问，或为站点配置 HTTPS 后再试。`;
  }
  if (reason === "unsupported_browser") {
    return "当前浏览器不提供麦克风接口，请升级浏览器，或改用 Chrome / Edge / Safari 的较新版本。";
  }
  if (reason === "no_media_recorder") {
    return "当前浏览器不支持音频录制（MediaRecorder 不可用），请更换浏览器后重试。";
  }
  return "";
}
