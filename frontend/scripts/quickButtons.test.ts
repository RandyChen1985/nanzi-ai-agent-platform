import assert from "node:assert/strict";
import {
  decodeQuickTarget,
  encodeQuickTarget,
  getQuickActionTooltipContent,
  isQuickHref,
  parseQuickButtons,
} from "../src/utils/quickButtons.ts";

const sqlTarget = "改用 meta_changelog 表查询 2-7 月每月用户数 AS month, COUNT(DISTINCT user_id) AS monthly_users FROM meta_changelog";
const rendered = parseQuickButtons(`[⚡ 🧙 改用 meta_changelog 表查询 2-7 月每月用户数](quick:${sqlTarget})`);

assert.equal(rendered.includes("quick-action-btn"), true);
assert.equal(rendered.includes("AS monthly_users FROM meta_changelog"), false);
assert.equal(rendered.match(/quick-action-btn/g)?.length, 1);

// Tooltip 与点击发送必须解同一个目标，避免「气泡写一个、点下去发另一个」。
assert.equal(
  decodeQuickTarget(`quick:${encodeQuickTarget(sqlTarget)}`),
  sqlTarget,
);
assert.equal(decodeQuickTarget("quick:%E6%94%B9%E6%88%90"), "改成");
assert.equal(decodeQuickTarget("quick:%2541"), "A", "保持既有双重解码语义");
assert.equal(decodeQuickTarget("quick:100%25"), "100%");
assert.equal(decodeQuickTarget("quick:100%"), "100%", "非法编码不应抛错");
assert.equal(decodeQuickTarget("quick:%E4%B8"), "%E4%B8", "截断编码应原样展示");
assert.equal(decodeQuickTarget(""), "");
assert.equal(isQuickHref("quick:next"), true);
assert.equal(isQuickHref("QUICK:next"), true);
assert.equal(isQuickHref("QuIcK:next"), true);
assert.equal(isQuickHref("  quick:next  "), true);
assert.equal(isQuickHref("https://example.com/quick:next"), false);
assert.equal(isQuickHref(""), false);

// 标签前的 🙋 / ⚡ 等装饰 emoji 不参与「是否不同」的比较。
const decoratedSame = getQuickActionTooltipContent("🙋 改成工作日才发", "改成工作日才发");
assert.equal(decoratedSame.label, "🙋 改成工作日才发");
assert.equal(decoratedSame.showTarget, false);
assert.equal(getQuickActionTooltipContent("🇨🇳 改成工作日才发", "改成工作日才发").showTarget, false);
assert.equal(getQuickActionTooltipContent("1️⃣ 改成工作日才发", "改成工作日才发").showTarget, false);

const different = getQuickActionTooltipContent(
  "改成工作日才发",
  "把每日安全简报改到工作日（周一至周五）08:30 发送，周末不推送。",
);
assert.equal(different.showTarget, true);
assert.equal(different.target.includes("08:30"), true);

assert.equal(getQuickActionTooltipContent(" 继续分析 ", "继续分析").label, "继续分析");
assert.equal(getQuickActionTooltipContent("继续分析", "").showTarget, false);
assert.equal(
  getQuickActionTooltipContent("现在手动跑一次", "现在手动跑一次").showTarget,
  false,
);
