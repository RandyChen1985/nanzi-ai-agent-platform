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

if (failures.length > 0) {
  console.error(`token_format: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('token_format: all checks passed');
