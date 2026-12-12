"""系统配置页三个管理 tab 的左栏宽度必须一致。

需求来源（用户）：在「参数配置 / 系统运维 / 日志管理」之间来回切时，左栏一会儿宽一会儿窄，
看着像布局在跳。三个 tab 的左栏承担同一角色（分组导航 / 二级导航 / 设置卡），
宽度应当对齐到同一个值。

同时也锁住「窄屏不固定宽度」：手机上该收成一行页签或单列，固定宽度会把右侧压死
（详见 test_system_config_mobile_diagnostics_contract.py）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/SystemConfig.vue"

#: 三个 tab 共用的左栏宽度（改这里就要同时改三处模板）
LEFT_COLUMN_PX = 264


@pytest.fixture(scope="module")
def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_params_tab_left_column(page: str) -> None:
    assert f"md:grid-cols-[{LEFT_COLUMN_PX}px_minmax(0,1fr)] md:gap-5" in page


def test_logs_tab_left_column(page: str) -> None:
    # 日志管理原来是 lg:grid-cols-3（左栏占 1/3），与参数配置的左栏宽度对不上
    assert f"lg:grid-cols-[{LEFT_COLUMN_PX}px_minmax(0,1fr)] lg:gap-5" in page
    assert "grid grid-cols-1 lg:grid-cols-3 gap-4 sm:gap-6" not in page


def test_logs_tab_children_do_not_assume_three_tracks(page: str) -> None:
    """右栏不许再写 `lg:col-span-2`。

    左栏从「lg:grid-cols-3 的 1/3」改成「固定 264px」后只剩两条轨道；
    右栏若还带 `col-span-2` 就会跨满两列、被挤到左栏下方（实测踩过一次）。
    """
    block = page.split("activeTab === 'logs'", 1)[1].split("activeTab === 'diagnostics'", 1)[0]
    assert "lg:grid-cols-3" not in block
    assert "lg:col-span-2" not in block
    assert "lg:grid-cols-[264px_minmax(0,1fr)]" in block


def test_diagnostics_tab_left_column(page: str) -> None:
    assert f'<aside class="flex shrink-0 lg:w-[{LEFT_COLUMN_PX}px]">' in page


def test_all_left_columns_use_the_same_width(page: str) -> None:
    """三处宽度字面量必须完全相同——只要有人单独改一处，这里就红。"""
    widths = set(re.findall(r"(md|lg):(?:grid-cols-\[|w-\[)(\d+)px", page))
    left_widths = {int(px) for _, px in widths}
    assert LEFT_COLUMN_PX in left_widths
    # 其余出现过的 px 栅格宽度只允许是行内控件列（380px），不能是左栏
    others = {px for px in left_widths if px != LEFT_COLUMN_PX}
    assert others <= {380}, f"出现了未登记的左栏宽度：{others}"
