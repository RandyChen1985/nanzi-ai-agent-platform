/**
 * 行为测试：输入框「一键清空」的撤销判定（`utils/composerClear.ts`）。
 *
 * 背景：独立评审指出契约测试全是源码字符串断言，挡不住「清空后又输入再点撤销
 * 会覆盖新内容」这类竞态。这里直接加载真实模块，锁住三件事：
 * 1. 只有输入框仍为空时才允许恢复快照（纯空白算空）；
 * 2. 知识库设置 chip 不算「附件」，不能出现在「已清空 N 个附件」里；
 * 3. 空/异常输入不能崩（SSR、null 快照）。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const {
  CLEAR_UNDO_MS,
  buildClearUndoLabel,
  countClearableAttachments,
  shouldRestoreClearSnapshot,
} = loadModule('frontend/src/utils/composerClear.ts');

const failures = [];
const check = (name, condition, detail = '') => {
  if (!condition) failures.push(detail ? `${name} —— ${detail}` : name);
};
const eq = (name, actual, expected) => {
  check(name, actual === expected, `实际 ${JSON.stringify(actual)}，应为 ${JSON.stringify(expected)}`);
};

// 1. 撤销窗口
eq('撤销窗口 5 秒', CLEAR_UNDO_MS, 5000);

// 2. 只有「仍然为空」才允许恢复
eq('空输入 + 无附件 → 允许撤销', shouldRestoreClearSnapshot('', 0), true);
eq('纯空白算空', shouldRestoreClearSnapshot('   \n ', 0), true);
eq('已有新文本 → 拒绝撤销', shouldRestoreClearSnapshot('新的输入', 0), false);
eq('只有新附件 → 拒绝撤销', shouldRestoreClearSnapshot('', 1), false);
eq('新文本 + 新附件 → 拒绝撤销', shouldRestoreClearSnapshot('x', 2), false);
eq('null 文本按空处理', shouldRestoreClearSnapshot(null, 0), true);
eq('undefined 文本按空处理', shouldRestoreClearSnapshot(undefined, 0), true);
eq('上传/录音/转写等在途写入态 → 拒绝撤销', shouldRestoreClearSnapshot('', 0, true), false);
eq('非在途且为空 → 允许撤销', shouldRestoreClearSnapshot('', 0, false), true);

// 3. 附件计数排除知识库设置
eq('普通附件计数', countClearableAttachments([{ type: 'local_file' }, { type: 'image' }]), 2);
eq('知识库设置不算附件', countClearableAttachments([{ type: 'knowledge_settings' }, { type: 'local_file' }]), 1);
eq('全是设置项 → 0', countClearableAttachments([{ type: 'knowledge_settings' }]), 0);
eq('null → 0', countClearableAttachments(null), 0);
eq('undefined → 0', countClearableAttachments(undefined), 0);
eq('缺 type 的元素按附件计', countClearableAttachments([{}]), 1);

// 4. 文案
eq('无附件文案', buildClearUndoLabel([]), '已清空输入');
eq('有附件文案', buildClearUndoLabel([{ type: 'local_file' }, { type: 'image' }]), '已清空输入与 2 个附件');
eq('只有设置项时不说附件', buildClearUndoLabel([{ type: 'knowledge_settings' }]), '已清空输入');
eq('null 快照文案', buildClearUndoLabel(null), '已清空输入');

if (failures.length > 0) {
  console.error(`composer_clear: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('composer_clear: all checks passed');
