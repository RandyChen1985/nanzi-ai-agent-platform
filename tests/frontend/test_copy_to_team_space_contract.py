"""前端契约：个人工作区 → 团队空间（复制到团队空间）。

用户诉求：个人目录里的文件/目录，能复制到**自己有编辑权限**的团队空间里。

这条链路与已有的「复制到我的目录」方向相反，所以刻意是两条独立通道：
- `copy-to-workspace`：团队/公共 → 本人工作区，只收单文件；
- `copy-to-team-space`：本人工作区 → 团队空间，支持整目录，目标要过写权限。

本文件钉住入出口条件、文案与安全边界。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
ENTRIES = ROOT / "frontend/src/utils/workspaceActionEntries.ts"
ICONS = ROOT / "frontend/src/utils/workspaceActionIcons.ts"
ROW_ACTIONS = ROOT / "frontend/src/components/workspace/WorkspaceRowActions.vue"
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"
API = ROOT / "frontend/src/utils/workspaceFilePreview.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_entry_only_on_personal_items_with_a_writable_space():
    """入口条件：个人条目 + 至少一个可写团队空间。

    团队条目上不该出现（它自己的反方向是「复制到我的目录」）；
    一个可写空间都没有时也不该出现——摆一个点了只会提示没地方的入口是噪音。
    """
    entries = _read(ENTRIES)
    assert "| 'copy-to-team-space'" in entries
    assert "entry('copy-to-team-space', '复制到团队空间', 'copy-to-team-space')" in entries
    block = entries.split("const teamCopyEntry = ", 1)[1].split("\n  ]", 1)[0]
    assert "ctx.hasWritableTeamSpace" in block, "缺少「有可写空间」判定"
    assert "!ctx.teamSpaceId" in block, "团队条目上也出现了该入口"


def test_entry_available_for_both_files_and_directories():
    """整目录共享是常见诉求，文件与目录都要给这一项。"""
    entries = _read(ENTRIES)
    # 目录分支与文件分支都引用同一个 teamCopyEntry
    assert entries.count("...teamCopyEntry") == 2, "文件/目录分支没有都给这一项"


def test_context_carries_writable_space_flag_from_can_write():
    """页面用后端下发的 `can_write`（空间内任意位置可写）判断，而不是 `my_permission`。"""
    view = _read(VIEW)
    block = view.split("const writableTeamSpaces = computed(", 1)[1].split("\n)", 1)[0]
    assert "space.can_write === true" in block
    # 根权限（my_permission）不能拿来当"能不能写"的判据：只看**代码行**，
    # 注释里提到它作为反例是允许的
    code_lines = [
        line for line in block.splitlines()
        if line.strip() and not line.strip().startswith("//")
    ]
    assert all("my_permission" not in line for line in code_lines), code_lines
    # 传进菜单上下文
    assert "hasWritableTeamSpace: writableTeamSpaces.value.length > 0" in view


def test_api_posts_to_dedicated_endpoint_with_ref_preference():
    api = _read(API)
    assert "'/api/v1/chat/fs/copy-to-team-space'" in api
    block = api.split("export async function copyToTeamSpace(", 1)[1].split("\n}", 1)[0]
    # ref 优先、path 回落（与项目其它寻址一致）
    assert "source_ref: source?.ref || null" in block
    assert "source_path: source?.path || null" in block
    # 不能复用反方向的接口
    assert "copy-to-workspace" not in block


def test_picker_skips_the_extra_step_when_only_one_writable_space():
    """只有一个可写空间时直接进目录选择：多一次无意义选择只会拖慢动作。"""
    view = _read(VIEW)
    block = view.split("const askCopyToTeamSpace = ", 1)[1].split("\n}", 1)[0]
    assert "const only = spaces.length === 1 ? spaces[0] : undefined" in block
    assert "openTeamCopyDirPicker(item, only)" in block
    # 一个都没有要明说
    assert "你还没有可编辑的团队空间" in block


def test_directory_picker_is_restricted_to_the_chosen_space():
    """目标选择器必须锁在该空间内：跨空间复制不在本能力范围，与其选完被拒不如先收窄。"""
    view = _read(VIEW)
    block = view.split("const openTeamCopyDirPicker = ", 1)[1].split("\n}", 1)[0]
    assert "restrictRootPath: root" in block
    assert 'mode: "copy-to-team"' in block
    # 对话框文案要跟着模式走
    assert "dirActionDialog?.mode === 'copy-to-team' ? '复制到团队空间'" in view


def test_submit_calls_the_new_endpoint_and_refreshes_spaces():
    view = _read(VIEW)
    block = view.split('if (action.mode === "copy-to-team") {', 1)[1].split("if (action.mode === \"copy\"", 1)[0]
    assert "copyToTeamSpace(addressOfItem(target), payload.parentPath)" in block
    # 目录复制要报文件数，而不是假装只复制了一个
    assert "created?.copied_files" in block
    # 团队空间用量变了，列表要刷
    assert "void loadTeamSpaces()" in block


def test_row_actions_forwards_the_event():
    row = _read(ROW_ACTIONS)
    assert '(e: "copy-to-team-space", item: RowItem): void' in row
    assert 'emit("copy-to-team-space", props.item)' in row


def test_icon_uses_outbound_direction():
    """个人 → 团队是「往外送」，图标方向不能和「复制到我的目录」（往里收）相同。"""
    icons = _read(ICONS)
    block_in = re.search(r'"copy-to-workspace": (\w+)', icons)
    block_out = re.search(r'"copy-to-team-space": (\w+)', icons)
    assert block_in and block_out, "图标映射缺失"
    assert block_in.group(1) != block_out.group(1)


def _context_keys(source: str, anchor: str) -> set[str]:
    """从 `buildWorkspaceItemMenuContext({ ... })` 里抽出传入的字段名。"""
    block = source.split(anchor, 1)[1]
    block = block.split("buildWorkspaceItemMenuContext({", 1)[1].split("})", 1)[0]
    keys = set()
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("..."):
            continue
        # 两种写法都要认：`item: props.item` 与 shorthand 的 `item,`
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*[,:]", stripped)
        if match:
            keys.add(match.group(1))
    return keys


def test_row_actions_component_forwards_has_writable_team_space():
    """组件内部**自己**构建菜单上下文，所以必须单独声明并透传该字段。

    踩过的坑：页面（右键菜单）传了，组件（行内 ⋯ 菜单）漏了，结果同一行
    「右键有、⋯ 没有」——用户点了 ⋯ 就是看不到「复制到团队空间」。
    """
    row = _read(ROW_ACTIONS)
    assert "hasWritableTeamSpace?: boolean" in row, "组件缺少该 prop"
    block = row.split("const entries = computed<ManageRowActionEntry[]>", 1)[1]
    block = block.split("buildWorkspaceItemMenuContext({", 1)[1].split("})", 1)[0]
    assert "hasWritableTeamSpace: props.hasWritableTeamSpace" in block


def test_both_menu_context_builders_pass_the_same_fields():
    """页面（右键）与组件（行内 ⋯）必须传同一组上下文字段。

    两处各自构建 context 是既有结构，无法合并（组件要在聊天抽屉里复用且不持有页面
    状态）。但字段集合必须一致——否则任何新增字段都只会在其中一处生效，表现为
    「右键有、⋯ 没有」这类极难自查的差异。
    """
    page_keys = _context_keys(_read(VIEW), "const buildContextEntriesForItem")
    row_keys = _context_keys(_read(ROW_ACTIONS), "const entries = computed<ManageRowActionEntry[]>")
    # 组件那份用 props 前缀取值，键名相同
    only_in_page = page_keys - row_keys
    only_in_row = row_keys - page_keys
    assert not only_in_page, f"这些字段只有右键菜单传了：{sorted(only_in_page)}"
    assert not only_in_row, f"这些字段只有行内菜单传了：{sorted(only_in_row)}"
