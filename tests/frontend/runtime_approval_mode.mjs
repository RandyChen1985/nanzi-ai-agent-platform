/**
 * 行为测试：生成中切换审批模式的「仅放宽」判定（前端与后端同口径）。
 * 严格度：deny < ask < allow < unattended；相同 / 收严 / 非法值都不算放宽。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const { isApprovalModeWidening } = loadModule('frontend/src/utils/approvalMode.ts');

const failures = [];
const check = (name, condition) => {
  if (!condition) failures.push(name);
};

check('ask → allow 是放宽', isApprovalModeWidening('ask', 'allow') === true);
check('ask → unattended 是放宽', isApprovalModeWidening('ask', 'unattended') === true);
check('allow → unattended 是放宽', isApprovalModeWidening('allow', 'unattended') === true);
check('deny → ask 是放宽', isApprovalModeWidening('deny', 'ask') === true);
check('allow → allow 不算放宽', isApprovalModeWidening('allow', 'allow') === false);
check('allow → ask 是收严', isApprovalModeWidening('allow', 'ask') === false);
check('unattended → allow 是收严', isApprovalModeWidening('unattended', 'allow') === false);
check('ask → deny 是收严', isApprovalModeWidening('ask', 'deny') === false);
check('非法目标不算放宽', isApprovalModeWidening('ask', 'bogus') === false);
check('非法当前值不算放宽', isApprovalModeWidening('bogus', 'allow') === false);

if (failures.length > 0) {
  console.error(`runtime_approval_mode: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}
console.log('runtime_approval_mode: all checks passed');
