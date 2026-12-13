"""「整组门控汇总」的判定行为契约。

需求背景：参数页的分组是「总开关 / 策略 + 若干从属分区」的结构。新装环境里沙箱默认宿主机、
知识库 / 邮件 / 图像默认关闭——如果按分区逐个铺占位条，打开一组会看到 2~5 个黄框、
几十个参数名和多个语义互斥的「开启并配置」按钮。

上一版把判定直接写在组件里，条件是「没有可编辑项」，而每个受门控的组都有一张可见的
总开关分区，两个条件互相排斥，汇总条**永远不会出现**；当时的契约只断言
`"activeGateSummary" in source`，死代码也能全绿。

所以这里做两件事：
1. 用 node 真跑一遍 ``frontend/src/utils/configGateSummary.ts``（照 maskEmail 的先例），
   把「什么时候收成一行」「收成一行后还留下哪些分区」逐个场景锁死；
2. 组件侧只断言**接线**（调用了纯函数、banner 渲染的是 summary 的字段）。
"""

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).resolve().parent / "config_gate_summary.mjs"
UTIL = ROOT / "frontend/src/utils/configGateSummary.ts"
PAGE = ROOT / "frontend/src/views/SystemConfig.vue"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_gate_summary_behaviour_via_node():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_util_covers_the_two_pitfalls():
    """纯函数里要写清两条坑：① 除开关外还有可编辑项就不能汇总；② 汇总时必须保留开关卡。"""
    util = UTIL.read_text(encoding="utf-8")
    assert "editableBeyondGate" in util
    assert "visibleItemCount > 0" in util
    assert "gateSwitchVisible" in util


def test_page_wires_the_pure_function():
    page = PAGE.read_text(encoding="utf-8")
    assert "from '../utils/configGateSummary'" in page
    assert "buildGateSummary(gateSummaryRows.value)" in page
    # 分区渲染走「保留开关卡」的过滤结果，而不是「有汇总就全隐藏」
    assert "sectionsToRender(gateSummaryRows.value, summary)" in page
    assert 'v-for="cfgSection in activeSectionsToRender"' in page
    # banner 渲染的是 summary 字段（不是另算一份）
    assert "activeGateSummary.total" in page
    assert "activeGateSummary.sections" in page
    # 门控开关就在下方卡里时不给按钮，避免和开关重复
    assert "!activeGateSummary.gateSwitchVisible" in page
