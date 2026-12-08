"""团队空间树的三处体验修正：副标题降噪、徽标收敛、选中态跟随路径。

用户看实现截图后提的三点：
1. 「这个用户名和时间可以浅一些吗」——副标题名字/时间两级色差仍偏重；
2. 「可编辑太显眼了，展开后都是可编辑，不好看」——默认权限不该被标注；
3. 「我切到团队空间下某目录，咋高亮还是在团队空间」——`activeSpaceId` 只表示
   「当前属于哪个空间」，点进子目录后仍成立，于是父行一直强高亮、子目录没有反馈。

顺带：`.trash` 等平台内部目录不该出现在「可访问子目录」里。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TREE = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"
PAGE = ROOT / "frontend/src/views/WorkspaceManage.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_subtitle_is_one_shared_faint_color():
    src = _read(TREE)
    # 名字与时间统一到 #a8b3c2，不再分 gray-500 / gray-400 两级
    assert "text-[10.5px] leading-4 text-[#a8b3c2]" in src
    assert 'class="font-medium text-gray-500 dark:text-gray-400"' not in src


def test_editable_badge_is_not_rendered():
    src = _read(TREE)
    # 空间行：「可编辑」不画，只标受限
    assert "function showPermissionBadge(space: TeamSpace): boolean {" in src
    assert "return permissionLabel(space) !== '可编辑'" in src
    assert 'v-else-if="showPermissionBadge(space)"' in src
    # 子目录行：徽标只画「只读」；可编辑时整块不渲染（title 里说明权限不算徽标）
    assert "child.my_permission === 'read'" in src
    assert ">只读</span>" in src
    # 徽标文案不能再是三选一的动态文本（那说明可编辑也会进 DOM）
    assert '{{ child.my_permission === \'write\' ? \'可编辑\' : \'只读\' }}</span>' not in src


def test_only_the_current_space_can_be_highlighted():
    """`activeSpaceRootPath` 只有一个值，不能拿它直接判所有行。

    线上踩过：两个团队空间同时高亮——因为同一个 root 前缀对每一行都成立。
    现在三态判定收进 `utils/teamSpaceSelection.ts` 的纯函数，由探针真跑覆盖；
    这里守住「组件必须先过 activeSpaceId 这道门」这个接线。
    """
    src = _read(TREE)
    assert "function isCurrentSpace(space: TeamSpace): boolean {" in src
    assert "return resolveSpaceSelection(isCurrentSpace(space), props.activeSpaceRootPath, props.currentPath)" in src
    # 组件里不许自己再写一遍前缀比较
    assert "current.startsWith(root" not in src


def test_selection_follows_current_path_not_space_id():
    src = _read(TREE)
    # 新增根路径 prop 与三态判定
    assert "activeSpaceRootPath?: string" in src
    assert "function isSpaceRootActive(space: TeamSpace): boolean {" in src
    assert "function isSpaceAncestorActive(space: TeamSpace): boolean {" in src
    assert "function isChildActive(child: TeamSpaceChildEntry): boolean {" in src
    # 弱选中用中性底板，强高亮才用主色
    assert "bg-slate-400/10 font-semibold text-gray-600" in src
    # 子目录选中态：主色淡底 + 左侧竖条
    assert "before:w-0.5 before:rounded-full before:bg-primary" in src
    # 子目录行必须真的用上 isChildActive
    assert "isChildActive(child)" in src


def test_page_passes_space_root_path_to_both_trees():
    src = _read(PAGE)
    assert "const activeSpaceRootPath = computed(() => {" in src
    # 桌面与移动端两处组件都要传，否则移动端仍然错位
    assert src.count(':active-space-root-path="activeSpaceRootPath"') == 2


def test_internal_directories_are_filtered_from_children():
    src = _read(PAGE)
    # 平台内部保留点目录（.trash / .deleted / .versions 等）始终被过滤；
    # 关闭 showHidden 时仍保持过滤所有点开头目录
    assert 'ALWAYS_HIDDEN_DOT_NAMES' in src
    assert 'if (ALWAYS_HIDDEN_DOT_NAMES.has(name.toLowerCase())) return false' in src
    assert 'return showHidden.value ? true : !name.startsWith(".")' in src
