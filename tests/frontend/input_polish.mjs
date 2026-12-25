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
  buildInputPolishContext,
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

// 6. 轻量上下文构建：裁剪近 3 轮、合并附件/知识库/数据集，且尊重强绑定忽略手选数据集
const emptyCtx = buildInputPolishContext({ messages: [], uploadedFiles: [] });
eq('空上下文 hasContext=false', emptyCtx.hasContext, false);
eq('空上下文 payload=null', emptyCtx.payload, null);

const richCtx = buildInputPolishContext({
  messages: [
    { role: 'user', content: 'q1' },
    { role: 'assistant', content: 'a1' },
    { role: 'user', content: 'q2' },
    { role: 'assistant', content: 'a2' },
    { role: 'user', content: 'q3' },
    { role: 'assistant', content: 'a3' },
    { role: 'user', content: 'q4' },
  ],
  agentName: '销售助手',
  agentDescription: '负责销售分析',
  datasets: ['华东销售看板'],
  uploadedFiles: [
    { type: 'knowledge_base', filename: '法务手册' },
    { type: 'file', filename: 'Q3清单.xlsx' },
    { type: 'knowledge_settings', filename: 'internal' },
  ],
});
eq('有上下文 hasContext=true', richCtx.hasContext, true);
eq('历史最多保留 6 条', richCtx.payload.recent_messages.length, 6);
eq('历史保留最新尾段', richCtx.payload.recent_messages[5].content, 'q4');
eq('提取数据集名', richCtx.payload.datasets[0], '华东销售看板');
eq('提取知识库名', richCtx.payload.knowledge_bases[0], '法务手册');
eq('提取附件名且忽略 knowledge_settings', richCtx.payload.attachments.length, 1);
check('生成可读参考标签', richCtx.tags.includes('近 3 轮对话') && richCtx.tags.includes('数据集：华东销售看板'));

const boundCtx = buildInputPolishContext({
  datasets: ['手选未绑定库'],
  uploadedFiles: [{ type: 'metadata_dataset', filename: '芯片未绑定库' }],
  ignoreUnboundDatasets: true,
});
eq('强绑定智能体忽略手选未绑定数据集', boundCtx.hasContext, false);

const parsedWithCtx = parseInputPolishResponse({
  data: {
    suggestion: '整理后',
    context_used: true,
    context_summary: ['近 1 轮对话', '数据集：华东销售看板'],
  },
});
eq('解析 contextUsed', parsedWithCtx.contextUsed, true);
eq('解析 contextSummary', parsedWithCtx.contextSummary.length, 2);

// 7. Review 回归：兼容前端 role='agent'、过滤欢迎语/报错、超预算保留最新消息
const agentRoleCtx = buildInputPolishContext({
  messages: [
    { role: 'agent', content: '你好，欢迎使用', isGreeting: true },
    { role: 'agent', content: '请求失败', errorDetail: { message: 'err' } },
    { role: 'user', content: '最旧' + 'A'.repeat(210) },
    { role: 'agent', content: '较旧' + 'B'.repeat(210) },
    { role: 'user', content: '中段1' + 'C'.repeat(210) },
    { role: 'agent', content: '中段2' + 'D'.repeat(210) },
    { role: 'user', content: '刚问的' + 'E'.repeat(210) },
    { role: 'agent', content: '刚答的' + 'F'.repeat(210) },
  ],
});
const keptMsgs = agentRoleCtx.payload.recent_messages;
eq('agent 角色归一为 assistant', keptMsgs[keptMsgs.length - 1].role, 'assistant');
check('超 1000 字预算时必须保留最新一条', keptMsgs[keptMsgs.length - 1].content.startsWith('刚答的'));
check('超预算优先裁掉最旧一条', !keptMsgs.some((m) => m.content.startsWith('最旧')));
const greetingOnlyCtx = buildInputPolishContext({
  messages: [{ role: 'agent', content: '你好，欢迎使用', isGreeting: true }],
});
eq('只有欢迎语不算有效对话上下文', greetingOnlyCtx.hasContext, false);
const descOnlyCtx = buildInputPolishContext({ agentDescription: '只配了描述没配名称的助手' });
eq('仅描述也有兜底标签', descOnlyCtx.tags[0], '当前智能体');
const skillSuffixCtx = buildInputPolishContext({
  skills: ['月报汇总'],
  uploadedFiles: [{ type: 'skill', filename: '月报汇总 (技能)' }],
});
eq('技能 filename 剥离尾部 (技能) 后可正常去重', skillSuffixCtx.payload.skills.length, 1);
eq('技能芯片名不含重复后缀', skillSuffixCtx.tags[0], '技能：月报汇总');

if (failures.length > 0) {
  console.error(`input_polish: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('input_polish: all checks passed');
