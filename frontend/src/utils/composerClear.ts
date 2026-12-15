/**
 * 输入框「一键清空」的纯逻辑：撤销窗口、撤销条件、文案。
 *
 * 抽出来是为了让 node 探针能直接验证竞态判断（`shouldRestoreClearSnapshot`），
 * 而不是在契约测试里只对着源码字符串断言——上一版评审里最大的风险正是
 * 「撤销覆盖新输入」这类分支，字符串断言挡不住。
 */

/** 清空后撤销入口保留的时长。 */
export const CLEAR_UNDO_MS = 3000;

/** 附件里 `knowledge_settings` 是设置项而不是文件，计数时不该算成「附件」。 */
export function countClearableAttachments(
  files: Array<{ type?: string }> | null | undefined,
): number {
  return (files || []).filter((file) => file?.type !== "knowledge_settings").length;
}

/**
 * 是否允许把清空快照写回输入框。
 *
 * 只有「输入框仍然为空，且未处于上传/语音录音/转写等在途写入态」时才允许：
 * 清空后用户可能已经重新打字、重新挂附件、或正在上传新文件/录音，
 * 此时撤销会把新内容盖掉或造成新旧附件混杂——救误清反而变成新的数据损坏。
 */
export function shouldRestoreClearSnapshot(
  currentText: string,
  currentFileCount: number,
  busy = false,
): boolean {
  if (busy) return false;
  return String(currentText || "").trim().length === 0 && currentFileCount === 0;
}

export function buildClearUndoLabel(
  files: Array<{ type?: string }> | null | undefined,
): string {
  const count = countClearableAttachments(files);
  return count > 0 ? `已清空输入与 ${count} 个附件` : "已清空输入";
}
