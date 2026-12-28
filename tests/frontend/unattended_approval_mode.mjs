/**
 * 行为测试：审批模式共享辅助（`utils/approvalMode.ts`）。
 *
 * 锁住「无人值守」的两个关键口径：
 * 1. 任务审批模式归一化：空值 → unattended（新任务默认），有值但非法 → ask（fail-closed）。
 * 2. 只有从其他模式手动切到 unattended 才需要二次确认；已在 unattended 不应重复弹。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const {
  isApprovalMode,
  normalizeTaskApprovalMode,
  needsUnattendedConfirmation,
} = loadModule('frontend/src/utils/approvalMode.ts');

const failures = [];
const check = (name, condition, detail = '') => {
  if (!condition) failures.push(detail ? `${name} —— ${detail}` : name);
};
const eq = (name, actual, expected) => {
  check(name, actual === expected, `实际 ${JSON.stringify(actual)}，应为 ${JSON.stringify(expected)}`);
};

check('ask 是合法模式', isApprovalMode('ask'));
check('allow 是合法模式', isApprovalMode('allow'));
check('deny 是合法模式', isApprovalMode('deny'));
check('unattended 是合法模式', isApprovalMode('unattended'));
check('空值不是合法模式', !isApprovalMode(''));
check('未知值不是合法模式', !isApprovalMode('auto'));
check('非字符串不是合法模式', !isApprovalMode(1));

eq('undefined → 默认 unattended', normalizeTaskApprovalMode(undefined), 'unattended');
eq('null → 默认 unattended', normalizeTaskApprovalMode(null), 'unattended');
eq('空字符串 → 默认 unattended', normalizeTaskApprovalMode(''), 'unattended');
eq('空白字符串 → 默认 unattended', normalizeTaskApprovalMode('   '), 'unattended');
eq('合法值原样保留', normalizeTaskApprovalMode('allow'), 'allow');
eq('大写合法值归一', normalizeTaskApprovalMode('ASK'), 'ask');
eq('unattended 原样保留', normalizeTaskApprovalMode('unattended'), 'unattended');
eq('非法值回退 ask（不能落到最松默认）', normalizeTaskApprovalMode('bogus'), 'ask');
eq('带空格的非法值回退 ask', normalizeTaskApprovalMode(' unknown '), 'ask');
eq('空数组按非法值回退 ask', normalizeTaskApprovalMode([]), 'ask');
eq('含空字符串的数组按非法值回退 ask', normalizeTaskApprovalMode(['']), 'ask');
eq('含空白字符串的数组按非法值回退 ask', normalizeTaskApprovalMode([' ']), 'ask');
eq('数字 0 按非法值回退 ask', normalizeTaskApprovalMode(0), 'ask');
eq('false 按非法值回退 ask', normalizeTaskApprovalMode(false), 'ask');

eq('ask → unattended 要确认', needsUnattendedConfirmation('ask', 'unattended'), true);
eq('allow → unattended 要确认', needsUnattendedConfirmation('allow', 'unattended'), true);
eq('deny → unattended 要确认', needsUnattendedConfirmation('deny', 'unattended'), true);
eq('unattended → unattended 不再确认', needsUnattendedConfirmation('unattended', 'unattended'), false);
eq('unattended → allow 不弹确认', needsUnattendedConfirmation('unattended', 'allow'), false);
eq('allow → allow 不弹确认', needsUnattendedConfirmation('allow', 'allow'), false);

if (failures.length > 0) {
  console.error(`unattended_approval_mode: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('unattended_approval_mode: all checks passed');
