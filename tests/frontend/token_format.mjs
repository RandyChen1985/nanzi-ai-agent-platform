/**
 * 行为测试：Token 数量格式化（`utils/tokenFormat.ts`）。
 *
 * 背景（用户反馈）：Token 统计页把「实际输出约 590K」显示成「59K」、
 * 「均次 820K」显示成「82K」。根因是 `trimDecimals` 在 `decimals = 0` 时
 * 仍执行 `.replace(/\.?0+$/, '')`——`(590000 / 1000).toFixed(0)` 得到 "590"，
 * 末尾的 0 被当成小数尾零削掉，数值直接少一个数量级（100000 更会显示成 1K）。
 *
 * 这里用 ts_module_loader 加载真实模块（不复制逻辑），锁住三件事：
 * 1. K 档整数结尾的 0 必须保留（590K / 820K / 100K / 120K）；
 * 2. 本来该去掉的小数尾零仍要去掉（1.20M → 1.2M、2.00M → 2M）；
 * 3. 其余档位（千分位、M/B、消息用量、输入提示）不受这次修复影响。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const {
  formatTokenCompact,
  formatTokenAxis,
  formatTokenFull,
  formatTokenInputHint,
  formatTokenUsageAmount,
  formatTokenIoRatio,
} = loadModule('frontend/src/utils/tokenFormat.ts');

const failures = [];
const check = (name, condition, detail = '') => {
  if (!condition) failures.push(detail ? `${name} —— ${detail}` : name);
};
const eq = (name, actual, expected) => {
  check(name, actual === expected, `实际 ${JSON.stringify(actual)}，应为 ${JSON.stringify(expected)}`);
};

// 1. 用户反馈的两个现场：K 档整数结尾的 0 不能被削掉
eq('590000 → 590K', formatTokenCompact(590000), '590K');
eq('820000 → 820K', formatTokenCompact(820000), '820K');
eq('输出消耗 590K 不会变 59K', formatTokenCompact(590_123), '590K');

// 2. ≥100K 的 K 档全部取整：这些值原本会被削成 1/10 甚至 1/100
eq('100000 → 100K', formatTokenCompact(100000), '100K');
eq('120000 → 120K', formatTokenCompact(120000), '120K');
eq('150000 → 150K', formatTokenCompact(150000), '150K');
eq('200000 → 200K', formatTokenCompact(200000), '200K');
eq('900000 → 900K', formatTokenCompact(900000), '900K');
eq('999000 → 999K', formatTokenCompact(999000), '999K');

// 3. 10K~100K 仍保留一位小数，尾零照常去掉
eq('10000 → 10K', formatTokenCompact(10000), '10K');
eq('12340 → 12.3K', formatTokenCompact(12340), '12.3K');
eq('99500 → 99.5K', formatTokenCompact(99500), '99.5K');

// 4. M / B 档的尾零处理不变（小数点是存在的，去零逻辑仍生效）
eq('1200000 → 1.2M', formatTokenCompact(1200000), '1.2M');
eq('2000000 → 2M', formatTokenCompact(2000000), '2M');
eq('20000000 → 20M', formatTokenCompact(20000000), '20M');
eq('1500000000 → 1.5B', formatTokenCompact(1500000000), '1.5B');
eq('2000000000 → 2B', formatTokenCompact(2000000000), '2B');

// 5. 阈值以下走千分位，不受影响
eq('1234 → 1,234', formatTokenCompact(1234), '1,234');
eq('9999 → 9,999', formatTokenCompact(9999), '9,999');
eq('0 → 0', formatTokenCompact(0), '0');
eq('null → 0', formatTokenCompact(null), '0');
eq('NaN → 0', formatTokenCompact(Number.NaN), '0');
eq('负数归零', formatTokenCompact(-500), '0');
eq('小数四舍五入', formatTokenCompact(590000.6), '590K');

// 6. 同一份口径的其它出口必须一致
eq('坐标轴与紧凑格式一致', formatTokenAxis(590000), '590K');
eq('完整千分位', formatTokenFull(590000), '590,000');
eq('消息用量 590K tok', formatTokenUsageAmount(590000), '590K tok');
eq('输入提示 590K', formatTokenInputHint(590000), '约合 590K Token（590,000）');

// 7. 输入 / 输出占比：保留两位小数 + 极小非零值兜底（用户反馈现场）
const reported = formatTokenIoRatio(1_219_605_652, 5_330_000);
eq('用户现场标签', reported.label, '入 99.56% · 出 0.44%');
eq('用户现场输入文案', reported.promptText, '99.56%');
eq('用户现场输出文案', reported.completionText, '0.44%');
check(
  '用户现场进度条不再把输出压成 0',
  reported.completionPercent > 0.43 && reported.completionPercent < 0.44,
  `实际 completionPercent=${reported.completionPercent}`,
);
check(
  '用户现场进度条两段之和等于 100',
  Math.abs(reported.promptPercent + reported.completionPercent - 100) < 1e-9,
  `实际和=${reported.promptPercent + reported.completionPercent}`,
);

// 极小非零输出（占比 ≤ 0.005%）：兜底为 >99.99% / <0.01%，不误显 0.00%
const tinyOut = formatTokenIoRatio(1_000_000_000, 10_000);
eq('极小非零输出标签', tinyOut.label, '入 >99.99% · 出 <0.01%');
check('极小非零输出进度条保持正数', tinyOut.completionPercent > 0, `实际 ${tinyOut.completionPercent}`);

// 极小非零输入（反向对称）
const tinyIn = formatTokenIoRatio(10_000, 1_000_000_000);
eq('极小非零输入标签', tinyIn.label, '入 <0.01% · 出 >99.99%');
check('极小非零输入进度条保持正数', tinyIn.promptPercent > 0, `实际 ${tinyIn.promptPercent}`);

// 边界：恰好 0.005%（四舍五入万分比会进到 10000），也应触发兜底而非 0.00%
const halfBpOut = formatTokenIoRatio(99_995, 5);
eq('0.005% 输出触发兜底', halfBpOut.label, '入 >99.99% · 出 <0.01%');

// 常规比例：万分比定点计算保证相加严格等于 100.00%
eq('2:1 占比和为 100.00%', formatTokenIoRatio(2, 1).label, '入 66.67% · 出 33.33%');
eq('1:1 占比', formatTokenIoRatio(1, 1).label, '入 50.00% · 出 50.00%');

// 全零与单侧为零
eq('全零占比', formatTokenIoRatio(0, 0).label, '入 0.00% · 出 0.00%');
eq('仅输入占比', formatTokenIoRatio(1000, 0).label, '入 100.00% · 出 0.00%');
eq('仅输出占比', formatTokenIoRatio(0, 1000).label, '入 0.00% · 出 100.00%');
eq('空值与负数归零', formatTokenIoRatio(null, -100).label, '入 0.00% · 出 0.00%');

if (failures.length > 0) {
  console.error(`token_format: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('token_format: all checks passed');
