"""Token 数量格式化（`frontend/src/utils/tokenFormat.ts`）回归契约。

## 背景

用户反馈 Token 统计页「实际输出约 590K 显示成 59K、均次 820K 显示成 82K」。

根因：`trimDecimals` 无条件执行 `.replace(/\\.?0+$/, '')`。K 档在 ≥100K 时用
`decimals = 0`，`(590000 / 1000).toFixed(0)` 得到纯整数 "590"，结尾的 0 被当成
小数尾零削掉 → "59"。错误不是只差一点：**每 10 个值里就有约 1 个少一个数量级**
（100000 → 1K、200000 → 2K），且出错的恰是最整、最容易出现在汇总卡上的数。

## 要求

1. 纯整数结果（无小数点）必须原样返回，不能去尾零；
2. 带小数点的结果继续去尾零（1.20M → 1.2M、2.00M → 2M）；
3. 该修复覆盖同口径的 `formatTokenAxis` / `formatTokenUsageAmount` /
   `formatTokenInputHint`（它们共用 `trimDecimals`）。

行为断言由 `tests/frontend/token_format.mjs` 加载真实 TS 模块执行（不复制逻辑），
本文件负责在 pytest 入口把它拉起来。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
TOKEN_FORMAT = ROOT / "frontend/src/utils/tokenFormat.ts"
RUNNER = Path(__file__).resolve().parent / "token_format.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_token_format_behaviour_via_node():
    """真实模块跑一遍：K 档整数结尾的 0 必须保留，M/B 档尾零照常去掉。"""
    result = subprocess.run(
        ["node", "--no-warnings", str(RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "token_format: all checks passed" in result.stdout


def test_trim_decimals_does_not_strip_integer_trailing_zero():
    """源码层兜底：`trimDecimals` 必须先判断是否存在小数点。"""
    source = TOKEN_FORMAT.read_text(encoding="utf-8")
    body = source[source.index("function trimDecimals"): source.index("export function normalizeTokenCount")]
    assert "includes('.')" in body, "纯整数结果不能再走去尾零分支，否则 590K 会退化成 59K"


def test_token_stats_and_overview_share_two_decimal_io_ratio_formatter():
    """Token 统计页与概览页必须共用 `formatTokenIoRatio`，禁止再把输入/输出占比取整。"""
    for rel_path in (
        "frontend/src/views/TokenStats.vue",
        "frontend/src/views/Overview.vue",
    ):
        source = (ROOT / rel_path).read_text(encoding="utf-8")
        assert "formatTokenIoRatio" in source, f"{rel_path} 未接入 formatTokenIoRatio"
        assert "Math.round((summaryData.value.prompt_tokens / sum) * 100)" not in source
        assert "Math.round((promptTokens.value / sum) * 100)" not in source
