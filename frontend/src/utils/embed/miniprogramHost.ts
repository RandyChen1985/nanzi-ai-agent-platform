// ---------------------------------------------------------------------------
// 微信小程序宿主适配
// ---------------------------------------------------------------------------
// 小程序 web-view 内不能触发 <a download>（会被微信拦截），
// 且 H5 → 小程序的唯一【即时】通道是 wx.miniProgram.*：
// wx.miniProgram 的 postMessage 只在后退/组件销毁/分享/复制链接时批量触发，
// 不具备实时性，因此不得用它做实时通知。
export const MINIPROGRAM_FILE_PAGE = "/pages/file/file";
export const MINIPROGRAM_CHAT_PAGE = "/pages/chat/chat";
export const MINIPROGRAM_NO_AGENT_HINT = "尚未开放智能体，请联系管理员";

/** 是否运行在微信小程序 web-view 内 */
export const isMiniprogramHost = (): boolean => {
  if (typeof window === "undefined") return false;
  const env = (window as any).__wxjs_environment;
  if (env === "miniprogram") return true;
  return /miniProgram/i.test(navigator.userAgent || "");
};

/** 交给小程序原生页打开文件；返回 true 表示已接管 */
export const openFileInMiniapp = (url: string): boolean => {
  const wx = (window as any).wx;
  if (!isMiniprogramHost() || !wx?.miniProgram?.navigateTo || !url) return false;
  wx.miniProgram.navigateTo({
    url: `${MINIPROGRAM_FILE_PAGE}?url=${encodeURIComponent(url)}`,
  });
  return true;
};

/** 让小程序重新签票并回到聊天页；返回 true 表示已接管 */
export const relaunchMiniappChat = (instanceId?: string): boolean => {
  const wx = (window as any).wx;
  if (!isMiniprogramHost() || !wx?.miniProgram?.reLaunch) return false;
  const query = instanceId ? `?instance_id=${encodeURIComponent(instanceId)}` : "";
  wx.miniProgram.reLaunch({ url: `${MINIPROGRAM_CHAT_PAGE}${query}` });
  return true;
};
