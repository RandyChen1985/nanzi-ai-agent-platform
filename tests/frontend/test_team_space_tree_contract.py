"""契约：工作空间左栏目录树组件（Task 12）。

组件只负责「展示 + 抛事件」，不持有任何请求、不写任何授权：取数与落库都在页面层。
因此这里的断言都落在源码契约上（真渲染另由 typecheck 与 compile_vue_templates 兜住）。

锁六件事：
1. 三组齐全：我的 / 公共资源 / 团队空间；
2. 团队空间每行的徽标来自 `my_permission`（`write` / `read` / 缺失=未知三态），
   **不允许**出现 `readonly` 布尔反推——同一份列表里每行可写性可能不同，布尔位一旦
   漏传就会把「能写」显示成「只读」；
3. 三类事件 `navigate` / `open-space` / `create-space` 齐备（页面据此导航、进空间、开新建）；
4. 「公共资源」整组由页面传入的 `publicEntries`（后端 `prefer=public_root` 根列表）驱动，
   为空时整组不渲染；组件里不硬编码 `branding / docs / skills` 这些子目录名，也不出现
   硬编码根路径；
5. 配色只用平台既有的中性灰 + 主色蓝，不留 violet / purple / emerald 的「AI 味」；
6. 团队空间行支持右键 / ⋯ 菜单，动作经 `space-action` 上报，面板「打开 / 授权 /
   编辑（改名）/ 删除」按 `is_owner` 收敛（普通成员只有「打开」）。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPONENT = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"


def _source() -> str:
    assert COMPONENT.exists(), "左栏目录树组件不存在：frontend/src/components/workspace/TeamSpaceTree.vue"
    return COMPONENT.read_text(encoding="utf-8")


def _public_links_body() -> str:
    """`publicLinks` 的计算体：公共条目只能来自 props，不能自己拼子目录名。"""
    text = _source()
    start = text.index("const publicLinks = computed")
    end = text.index("const showPublicGroup")
    return text[start:end]


def test_tree_has_three_groups_and_permission_badges():
    text = _source()
    for group in ("我的", "公共资源", "团队空间"):
        assert group in text
    assert "my_permission" in text
    # 真正的负向断言：不许用 readonly 布尔位反推权限（注释里的决策记录不算代码）
    for pattern in (r"readonly\?:", r":readonly\b", r"\breadonly=", r"props\.readonly"):
        assert not re.search(pattern, text), (
            f"团队行权限必须来自 my_permission，不能用 readonly 布尔反推：命中 {pattern}"
        )
    assert "可编辑" in text and "只读" in text


def test_permission_badge_has_an_unknown_state():
    """`my_permission` 为 null 时既不能落成「只读」，也不能说成「未知」。

    后端 `null` 的语义是「空间根没有直接授权，只有某些子目录被授权」，是刻意下发的值。
    早期文案写「权限未知：后端未下发 my_permission」，会让这类成员以为权限系统坏了；
    现在如实说「按目录」，title 解释「空间根未直接授权，可进入后查看」。
    """
    text = _source()
    state_body = text.split("function permissionState", 1)[1].split("function permissionLabel", 1)[0]
    for state in ("'write'", "'read'", "'unknown'"):
        assert state in state_body, f"徽标三态缺少：{state}"
    # 中性态文案必须表达「按目录授权」而不是「权限未知」
    assert "按目录" in text
    assert "权限未知" not in text
    assert "空间根未直接授权" in text
    # 中性态仍用虚线边框区分，不能与「只读」同款
    class_body = text.split("function permissionClass", 1)[1].split("function spaceRowClass", 1)[0]
    assert "border-dashed" in class_body
    assert "permissionHint" in text


def test_tree_emits_navigate_and_open_space():
    text = _source()
    assert "defineEmits" in text
    assert "navigate" in text
    assert "open-space" in text
    assert "create-space" in text


def test_tree_never_derives_permission_from_a_readonly_boolean():
    """徽标只认 `my_permission`：组件不得声明或绑定任何 readonly 布尔位。

    注释里写「为什么不用它」是允许的（那是决策记录），但代码里不能真的出现这个
    prop 或绑定——否则同一次渲染里「能写」和「只读」会打架。
    """
    text = _source()
    for pattern in (r"readonly\?:", r":readonly\b", r"\breadonly=", r"props\.readonly"):
        assert not re.search(pattern, text), (
            f"团队行权限必须来自 my_permission，不能用 readonly 布尔反推：命中 {pattern}"
        )


def test_public_group_is_driven_by_backend_entries():
    """I4：公共资源条目来自后端（`publicEntries`），组件内不得硬编码子目录名。

    老实现里组件硬编码 `publicRoot/branding|docs|skills`，页面却没传 `publicRoot`，
    整组成了死代码；`skills` 在部分部署下不在公共根，拼出来还是 403 死链。
    """
    text = _source()
    assert "publicEntries" in text
    # 不再靠「根路径 + 组件自己拼子目录」
    assert "publicRoot" not in text
    assert ":public-root=" not in text
    # 「公共资源」那一组的外层容器必须带 v-if，条目为空时整组（含表头）都不渲染
    assert re.search(r'<div[^>]*\bv-if="[^"]*[Pp]ublic[^"]*"', text, re.S), (
        "「公共资源」组必须按 publicEntries 是否为空整组条件渲染"
    )
    # 条目路径只能来自 props，不能出现 `${root}/branding` 之类的拼接
    public_body = _public_links_body()
    assert "props.publicEntries" in public_body
    for name in ("branding", "docs", "skills"):
        assert name not in public_body, f"公共资源子目录不能硬编码：{name}"
    assert "${root}" not in public_body
    # 不硬编码根路径：所有路径都由 props 拼出来
    assert "/agent_workspaces/" not in text
    assert "/data/" not in text


def test_team_space_colors_stay_on_primary_and_neutral_gray():
    """团队空间配色只用平台已有的中性灰 + 主色蓝，不再出现 violet / purple / emerald。"""
    text = _source()
    lowered = text.lower()
    for token in ("violet", "purple", "emerald"):
        assert token not in lowered, f"团队空间配色不应再出现 {token}（改成 primary 或中性灰）"
    # 选中态：三组（我的 / 公共资源 / 团队空间）统一为「极淡底 + 中性深灰字」，
    # 主色只留在图标上——早期是 bg-primary/10 text-primary，双行之后整行像被点亮，已收掉
    assert "bg-primary/[0.05] font-semibold text-gray-700 dark:bg-primary/10 dark:text-gray-200" in text
    # 「我的 / 公共资源」与团队空间行共用同一个常量，避免再分叉
    assert "const mineRowClass =" in text
    # 徽标：仍是 primary / 中性灰两档，但**不做高亮**——团队空间绝大多数行都是「可编辑」
    # （自己的空间），给蓝底 + 加粗只会让左栏一片蓝色噪音、盖过空间名本身。
    # 所以三档统一「无底色 + 淡边框 + 淡文字」，字号与「公共资源·只读」胶囊同级（9px）。
    assert "border-primary/20 text-primary/70" in text
    assert "border-gray-300 text-gray-500" in text
    # 不能退回高亮样式（蓝底 / 加粗）
    assert "bg-primary/5 text-primary" not in text
    assert "text-[10px] font-semibold" not in text
    # 徽标字号与左侧「只读」胶囊一致
    assert 'px-1 py-px text-[9px] font-normal' in text
    # 深色模式跟着改，不是只改亮色（选中态取最淡档：亮色 5%、深色 10%）
    assert "dark:bg-primary/10 dark:text-gray-200" in text
    assert "dark:text-primary-bright" in text


def test_team_space_row_menu_is_manager_gated_and_reports_actions():
    """右键 / ⋯ 共用一份菜单；菜单项按 can_manage 收敛，动作一律经 space-action 上报。"""
    text = _source()
    assert '@contextmenu.prevent="openSpaceMenu(space, $event)"' in text
    assert 'toggleSpaceMenu(space, $event)' in text
    assert "⋯" in text
    for label in ("打开", "授权", "编辑（改名）", "删除"):
        assert label in text, f"菜单缺少动作：{label}"
    # 普通成员只有「打开」：管理项都在 can_manage（owner 或平台管理员）为真时才追加
    assert "space.can_manage === true" in text
    assert "space-action" in text
    # 面板 Teleport 到 body + fixed 坐标：父级 overflow-y-auto 裁不到
    assert '<Teleport to="body">' in text
    assert "fixed z-[1200]" in text
    # 点击外部 / Esc 关闭
    assert "onDocumentClick" in text
    assert "Escape" in text
