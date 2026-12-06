"""契约：团队文件「复制到我的目录」可选目标目录 + 行菜单分组分隔线。

用户截图反馈的两件事：

1. 聊天抽屉「浏览工作空间」里，团队文件的 `⋯` → 「复制到我的目录」**没有目录选择**，
   副本直接落在「我的目录」根；而用户此刻还在团队视图里，既看不到副本也不知道落在哪。
   后端 `target_dir` 早就支持（`copyFileToWorkspace(sourcePath, targetDir?)`），只是没传。
2. 工作空间页里同一个文件的菜单**没有**这一项：入口条件写成 `isTeamReadonly(item)`，
   只读文件才给，可编辑空间里的文件被排除——与抽屉侧（不分读写一律给）不一致。
3. 菜单十来个动作平铺一排，「下载」紧挨着「删除」，误点代价不对等，需要视觉分组。

这里锁四件事：
- 抽屉点击「复制到我的目录」只打开目录选择弹层，不再直接复制；
- 弹层提交后把选中的目录作为 `target_dir` 传给 `copyFileToWorkspace`；
- 工作空间页的入口放宽到「团队条目」（读写都给），且仍受「非目录 / 非回收站」约束；
- 菜单按语义分组，组间自动插分隔线，缺项不留空线，表头后不重复画线。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRAWER = ROOT / "frontend/src/components/embed/WorkspaceBrowserDrawer.vue"
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"
ROW_ACTIONS = ROOT / "frontend/src/components/workspace/WorkspaceRowActions.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_drawer_copy_opens_directory_picker_instead_of_copying_to_root():
    src = _read(DRAWER)

    menu_handler = src.split("const onTeamMenuCopy = () => {", 1)[1].split("\n}", 1)[0]
    assert "teamCopyTarget.value = item" in menu_handler, "点击后应打开目标目录选择，而不是直接复制"
    assert "copyFileToWorkspace" not in menu_handler, "菜单点击处不允许再直接发起复制"

    # 目录选择弹层：只选目录（隐藏文件名输入），提交后复制
    assert 'title="复制到我的目录"' in src
    assert "hide-name-input" in src
    assert ':visible="!!teamCopyTarget"' in src
    assert '@save="submitTeamCopy"' in src


def test_drawer_submit_passes_selected_directory_as_target_dir():
    src = _read(DRAWER)
    submit = src.split("const submitTeamCopy = async", 1)[1].split("\nconst openTeamSpace", 1)[0]

    assert "copyFileToWorkspace(item.path, parentPath)" in submit, (
        "必须把用户选中的目录作为 target_dir 传下去，否则副本仍会落在我的目录根"
    )
    assert "parentPath" in submit
    # 落点必须可读：toast 里报目录名，而不是让用户自己去猜或看绝对路径
    assert "dirLabel" in submit
    assert "已复制到" in submit


def test_workspace_page_offers_copy_for_every_team_item_not_just_readonly():
    src = _read(VIEW)

    assert ':allow-copy-to-workspace="isTeamItem(item)"' in src
    assert ':allow-copy-to-workspace="isTeamReadonly(item)"' not in src, (
        "只读限制会让可编辑团队文件在页面上缺这一项，与抽屉侧不一致"
    )
    assert src.count(':allow-copy-to-workspace="isTeamItem(item)"') == 3, "三处行操作都要接上"

    team_item_fn = src.split("const isTeamItem", 1)[1].split("\n", 1)[0]
    assert "my_permission != null" in team_item_fn
    # 只读判定本身仍保留（canManageItem 等仍在用）
    assert "const isTeamReadonly" in src


def test_row_menu_groups_actions_with_separators():
    src = _read(ROW_ACTIONS)

    assert "const MENU_GROUP: Record<string, number>" in src
    assert "const withGroupSeparators" in src
    assert "return withGroupSeparators(result)" in src, "分组必须在最终 entries 上收口"

    # 分组口径：查看 < 取出与引用 < 管理 < 危险（危险组必须是最后一段）
    group_fn = src.split("const MENU_GROUP", 1)[1].split("const groupOf", 1)[0]
    for key in ("preview", "download", "'file-versions'", "'download-zip'"):
        assert f"{key}: 0" in group_fn, key
    for key in ("'copy-to-workspace'", "share", "'copy-path'"):
        assert f"{key}: 1" in group_fn, key
    for key in ("rename", "move"):
        assert f"{key}: 2" in group_fn, key
    for key in ("delete", "purge", "'empty-trash'"):
        assert f"{key}: 3" in group_fn, key

    # 缺项不留空线 + 表头后不重复画线
    helper = src.split("const withGroupSeparators", 1)[1].split("const entries = computed", 1)[0]
    assert "prev.key === 'header'" in helper
    assert "groupOf(entry.key) > groupOf(prev.key)" in helper

    # ★ 必须先按组稳定排序再插线：用户实测「删除」曾被排到「复制到我的目录」上面，
    #   因为后者是末尾兜底追加的；只插线不重排，危险操作就会夹在两组之间。
    assert "const ordered = list" in helper, "分组必须重排，而不只是插线"
    assert ".sort(" in helper
    assert "groupOf(a.entry.key) - groupOf(b.entry.key) || a.index - b.index" in helper, (
        "排序必须稳定（同组保持原顺序），且危险组（3）永远落到最后"
    )
    assert "header: -1" in group_fn, "表头项必须排最前，否则会被默认组号排到中间"
    assert "ordered.map((entry, index) => {" in helper, "分隔线要在排序后的序列上计算"

    # 渲染层已有 separatorBefore → role="separator"（分组靠它生效）
    assert 'role="separator"' in src
    assert 'v-if="entry.separatorBefore"' in src
