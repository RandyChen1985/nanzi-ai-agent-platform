"""团队空间树行「谁 · 多久前建的」契约。

用户需求（截图）：「有没有什么比较直观的方式，显示这个空间谁创建的，什么时候创建的……
是不是可以搞成双行显示，副标题之类」——选定方案 A：双行，第二行写「创建者 · 3 天前创建」。

数据现状：列表接口原本已返回 `owner_user_name`，`created_at` 只在属性面板接口里有；
本次给 `SpaceItem` 补上 `created_at`（字段本来就在模型上，不涉及迁移），
前端把副标题文案抽到 `utils/teamSpaceMeta.ts`，由 `team_space_meta_probe.cjs` 真跑验证。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TREE = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"
META = ROOT / "frontend/src/utils/teamSpaceMeta.ts"
API = ROOT / "frontend/src/api/fsTeam.ts"
ENDPOINT = ROOT / "app/api/v1/endpoints/fs_team.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _code_only(path: Path) -> str:
    """去掉注释后的正文：注释里解释「不显示时间未知」是允许的，断言只针对代码。"""
    text = _read(path)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    return text


def test_backend_space_item_exposes_created_at():
    src = _read(ENDPOINT)
    # schema 上要有字段
    assert "created_at: Optional[str] = None" in src
    # 组装 SpaceItem 时要从模型取（与 overview 同源，两处不一致会像两个不同的时间）
    assert src.count('created_at=_iso_or_none(getattr(space, "created_at", None)),') >= 2


def test_frontend_type_has_created_at():
    src = _read(API)
    block = src[src.index("export interface TeamSpace {") : src.index("/** 空间属性详情")]
    assert "created_at?: string | null" in block


def test_tree_row_renders_two_lines():
    src = _read(TREE)
    # 行按钮改成 items-start，内部再分两层
    assert 'class="flex min-w-0 flex-1 items-start gap-2 rounded-lg px-2 py-1.5 text-left"' in src
    # 第二行存在且是小字、单行省略
    assert "spaceMetaLine(space)" in src
    # 副标题压到 #a8b3c2（比空间名弱两级），名字与时间不再分两种深浅
    assert "text-[10.5px] leading-4 text-[#a8b3c2]" in src
    assert "truncate" in src
    # 权限徽标仍在第一行（不能被挤到副标题那行）
    line1 = src[src.index('class="flex min-w-0 items-center gap-1.5"') :]
    assert "permissionLabel(space)" in line1[: line1.index("spaceMetaLine(space)")]


def test_tree_uses_shared_helper_functions():
    src = _read(TREE)
    for fn in ("spaceOwnerLabel", "spaceCreatedRelative", "spaceMetaLine", "spaceMetaTitle"):
        assert fn in src, fn
    # 文案别在组件里另写一份：必须来自 utils
    assert "from '@/utils/teamSpaceMeta'" in src
    assert "function spaceOwnerLabel(" not in src


def test_meta_helper_defines_all_edge_branches():
    src = _code_only(META)
    assert "'已删除账号'" in src
    assert "'未指派负责人'" in src
    # 缺 created_at 时整段省略，不写「时间未知」
    assert "时间未知" not in src
    # 天粒度相对时间的三档
    for token in ("'刚刚'", "'昨天'", "分钟前", "小时前", "天前"):
        assert token in src, token
    # 不允许 import 分钟级的 formatRelativeTime（会得到「2026-08-15 10:22创建」）
    assert "formatRelativeTime" not in src


def test_meta_line_never_emits_dangling_separator():
    """真正的边界由探针真跑覆盖；这里守住拼接写法本身。"""
    src = _read(META)
    assert "return created ? `${owner} · ${created}` : owner" in src
    # 模板改成两端对齐后不再用「·」拼接：左边创建者、右边时间，时间缺失整块不渲染
    tree = _read(TREE)
    assert "flex items-baseline justify-between gap-2" in tree
    assert 'v-if="spaceCreatedRelative(space)"' in tree
