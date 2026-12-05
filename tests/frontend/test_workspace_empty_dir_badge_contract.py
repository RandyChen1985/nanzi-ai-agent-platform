"""契约：空目录标记只认「确定是空」，不能把「读不到」显示成「空的」。

需求来源（用户，对着工作空间根目录截图）：「如果这个目录是空的，能有个什么标记吗」。
选定方案 A：列表「大小」列出现一枚浅灰「空」徽标。

后端的 `is_empty` 是三态（`true` / `false` / `null`）：
- `null` 意味着「读不到 / 无权限 / 条目来自搜索接口」；
- 前端只要写成 `v-if="item.is_empty"` 或 `item.is_empty !== false`，就会把 `null` 一路
  标成「空」——用户看到「空」点进去却是权限错误，比没有标记更误导。

所以这里钉死渲染口径：三处视图（桌面表格 / 移动端行 / 卡片）都用 `=== true`，
并且都排除回收站。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "WorkspaceManage.vue"
BADGE = ROOT / "frontend" / "src" / "components" / "workspace" / "WorkspaceEmptyDirBadge.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_badge_component_exists_and_reads_as_empty():
    src = _read(BADGE)
    assert ">空</span>" in src, "徽标文案应为「空」"
    assert "title" in src, "悬停要说明这是什么，不能只靠一个字"
    assert "null" in src, "组件注释必须写清三态语义，否则后来者容易改成真值判断"


def test_all_three_views_use_strict_true_check():
    page = _read(PAGE)
    assert page.count("item.is_empty === true") == 3, (
        "桌面表格 / 移动端行 / 卡片三处都要渲染空目录标记，且必须严格判 === true"
    )
    # 真值判断会把 null（读不到 / 搜索接口）一起标成空
    assert 'v-if="item.is_empty"' not in page, "禁止真值判断：null 不是「空」"
    assert "item.is_empty !== false" not in page, "禁止把「未知」当「空」"


def test_badge_is_hidden_in_trash():
    """回收站里的目录不该标「空」：那里的语义是「被删掉的目录」。"""
    page = _read(PAGE)
    assert page.count("!inTrash && item.is_dir && item.is_empty === true") == 3


def test_fs_item_type_documents_tristate():
    page = _read(PAGE)
    assert "is_empty?: boolean | null" in page, "FsItem 必须是三态字段"
