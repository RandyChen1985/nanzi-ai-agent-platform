/**
 * 行为测试：输入框「优化表达」的纯逻辑（`utils/inputPolish.ts`）。
 *
 * 锁定三件事：
 * 1. 星星只在桌面端出现（用户确认移动端空间太小，先不做）；
 * 2. 撤销只覆盖「仍然停在我们刚替换上去的那段文字」的输入框；
 * 3. 模型响应/错误归一化不把不可用的建议当成可用。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const {
  INPUT_POLISH_UNDO_MS,
  INPUT_POLISH_MAX_CHARS,
  shouldShowInputPolishTrigger,
  canPolishInput,
  isInputPolishTooLong,
  shouldRestoreInputPolish,
  parseInputPolishResponse,
  inputPolishErrorMessage,
} = loadModule('frontend/src/utils/inputPolish.ts');

const failures = [];
const check = (name, condition, detail = '') => {
  if (!condition) failures.push(detail ? `${name} —— ${detail}` : name);
};
const eq = (name, actual, expected) => {
  check(name, actual === expected, `实际 ${JSON.stringify(actual)}，应为 ${JSON.stringify(expected)}`);
};

// 1. 撤销窗口
eq('撤销窗口 8 秒', INPUT_POLISH_UNDO_MS, 8000);

// 2. 桌面端可见性：移动端 / 锁定态都不出现
eq('桌面端空闲 → 显示星星', shouldShowInputPolishTrigger(false, false), true);
eq('移动端 → 不显示星星', shouldShowInputPolishTrigger(true, false), false);
eq('生成中 → 不显示星星', shouldShowInputPolishTrigger(false, true), false);
eq('空输入不能优化', canPolishInput('   \n ', false, false), false);
eq('有内容可优化', canPolishInput('那个报销怎么弄', false, false), true);
eq('移动端有内容也不可优化', canPolishInput('那个报销怎么弄', true, false), false);
eq('锁定态不可优化', canPolishInput('那个报销怎么弄', false, true), false);
eq('2000 字不超限', isInputPolishTooLong('字'.repeat(INPUT_POLISH_MAX_CHARS)), false);
eq('2001 字超限', isInputPolishTooLong('字'.repeat(INPUT_POLISH_MAX_CHARS + 1)), true);

// 3. 撤销必须仍是我们刚替换的那段（不许覆盖新输入）
eq('输入仍是建议 → 可撤销', shouldRestoreInputPolish('原文', '建议', '建议'), true);
eq('用户又改了内容 → 不可撤销', shouldRestoreInputPolish('原文', '建议', '建议 + 新内容'), false);
eq('输入已清空 → 不可撤销', shouldRestoreInputPolish('原文', '建议', ''), false);
eq('空建议不能作为撤销快照', shouldRestoreInputPolish('原文', '   ', '   '), false);

// 4. 响应归一化（axios 包装的 data 与裸 payload 都接受）
const parsed = parseInputPolishResponse({
  code: 200,
  data: {
    suggestion: '  我想了解报销流程：需要准备哪些材料？  ',
    changes: ['补了所需材料', '', '  '],
    questions: ['是差旅报销还是日常报销？'],
    variant: 2,
  },
});
eq('取建议正文', parsed.suggestion, '我想了解报销流程：需要准备哪些材料？');
eq('过滤空改动', parsed.changes.length, 1);
eq('问句透传', parsed.questions[0], '是差旅报销还是日常报销？');
eq('版本号透传', parsed.variant, 2);

eq(
  '裸 payload 也接受',
  parseInputPolishResponse({ suggestion: '请说明你的问题。' }).suggestion,
  '请说明你的问题。',
);

let threw = false;
try {
  parseInputPolishResponse({ code: 200, data: { changes: ['没有建议'] } });
} catch {
  threw = true;
}
check('缺建议正文 → 抛错', threw);

threw = false;
try {
  parseInputPolishResponse(null);
} catch {
  threw = true;
}
check('空响应 → 抛错', threw);

// 5. 错误文案：优先用后端 detail，其次按状态/超时给可读的提示
eq(
  '透出后端 detail',
  inputPolishErrorMessage({ response: { status: 429, data: { detail: '优化请求过于频繁，请稍后再试' } } }),
  '优化请求过于频繁，请稍后再试',
);
check(
  '非字符串 detail 回退',
  inputPolishErrorMessage({ response: { status: 422, data: { detail: [{ msg: 'bad' }] } } }).length > 0,
);
eq('超时提示', inputPolishErrorMessage({ code: 'ECONNABORTED' }), '模型响应超时，请稍后再试');
eq(
  '网络错误提示',
  inputPolishErrorMessage({ request: {} }),
  '网络连接失败，请检查网络后重试',
);
eq('兜底提示', inputPolishErrorMessage(null), '这次没整理好，可以再试一次');

if (failures.length > 0) {
  console.error(`input_polish: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('input_polish: all checks passed');
