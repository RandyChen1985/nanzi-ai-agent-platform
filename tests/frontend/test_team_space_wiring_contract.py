"""工作空间页接入团队空间的契约（Task 13）。

锁定四件事：
1. 页面真的挂上了 `TeamSpaceTree`，并在 `onMounted` 里拉 `listTeamSpaces()`；
2. 团队条目的可写性来自后端 `my_permission`，不是 `readonly` 布尔位；
3. 左栏只在桌面端（`md:`）出现，移动端复用同一个组件而不是另造导航；
4. 团队目录一律由 `inferDataBaseDir()` 推出来，不许硬编码 `/data`。

行为层面的断言（菜单项矩阵、权限合成）由 `workspace_action_entries.mjs` 与
`test_team_space_tree_contract.py` 覆盖，这里只钉接线。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"
TREE = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"
ROW_ACTIONS = ROOT / "frontend/src/components/workspace/WorkspaceRowActions.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_view_mounts_tree_and_loads_spaces():
    text = _read(VIEW)
    assert "TeamSpaceTree" in text
    assert "listTeamSpaces" in text
    assert "my_permission" in text


def test_view_uses_my_permission_not_readonly_for_team_rows():
    text = _read(VIEW)
    assert "isTeamEditable" in text


def test_spaces_are_loaded_on_mount_and_failure_never_wipes_the_rail():
    """团队空间不是首屏必需数据：接口 404/500 不能把整页打成白屏，也不能清掉旧列表。

    M1：刷新失败保留旧列表（只有**首次**失败才落空数组），连续失败只 toast 一次；
    并发请求用 `spacesSeq` 丢弃过期响应。
    """
    text = _read(VIEW)
    body = text.split("async function loadTeamSpaces", 1)[1].split("\n}\n", 1)[0]
    assert "await listTeamSpaces()" in body
    # 首次失败落空数组（页面照常可用），不能 rethrow 或置 loadFailed
    assert "teamSpaces.value = []" in body
    assert "if (!teamSpacesLoaded.value) teamSpaces.value = []" in body
    assert "throw" not in body
    assert "loadFailed" not in body
    # 过期响应丢弃（慢请求后到不能覆盖新结果）
    assert "++spacesSeq" in body
    assert "if (seq !== spacesSeq) return" in body
    # 失败要有提示，且只提示一次
    assert "showToast" in body
    assert "spacesFailureNotified" in body
    # 挂载时就要拉一次
    mounted = text.split("onMounted(() => {", 1)[1].split("\n})", 1)[0]
    assert "loadTeamSpaces" in mounted


def test_desktop_rail_is_md_only_and_mobile_reuses_the_same_component():
    """左栏只在 md 及以上显示；移动端在「+ 操作」Bottom Sheet 里开同一个组件。"""
    text = _read(VIEW)
    aside = text.split("<aside", 1)[1].split("</aside>", 1)[0]
    assert "hidden" in aside
    assert "md:block" in aside
    assert "<TeamSpaceTree" in aside
    # 组件出现两次：桌面左栏 + 移动端 Bottom Sheet
    assert text.count("<TeamSpaceTree") == 2
    tree_sheet = text.split("mobileTreeSheetOpen", 1)[1]
    assert "<TeamSpaceTree" in tree_sheet


def test_public_group_feeds_both_trees_from_backend_entries():
    """I4：公共资源分组由后端 `prefer=public_root` 的条目驱动，两组都要接上。"""
    text = _read(VIEW)
    assert "async function loadPublicEntries" in text
    assert 'params: { prefer: "public_root" }' in text
    # 桌面左栏 + 移动端 Sheet 各一处
    assert text.count(':public-entries="publicEntries"') == 2
    assert "void loadPublicEntries()" in text


def test_enter_space_commits_active_id_only_after_load_succeeds():
    text = _read(VIEW)
    body = text.split("async function enterTeamSpace", 1)[1].split("\n}\n", 1)[0]
    assert "teamRootFor(space)" in body
    # 进空间用 `team/<space_id>`（不用 slug）：地址栏与面包屑里只能出现空间 id
    assert "const ref = `team/${space.id}`" in body
    assert "await load(ref, { silentError: true })" in body
    assert "activeSpaceId.value = space.id" in body
    # M2：先 load，确认落点在该空间目录内，才写 activeSpaceId——否则高亮与内容会不一致
    assert body.index("await load(ref, { silentError: true })") < body.index("activeSpaceId.value = space.id")
    # H17：失败判定改用 `load()` 的三态结局，而不是全局 `loadFailed`——
    # 后者在并发导航时反映的是别的请求的状态，会把 stale 误判成失败。
    assert "outcome === 'stale'" in body
    assert "outcome === 'error'" in body
    assert "isWithinDirectory" in body
    failure_branch = body.split("if (outcome === 'error'", 1)[1]
    assert failure_branch.index("return") < failure_branch.index("activeSpaceId.value = space.id")
    # data 根只能反推，不能写死
    helper = text.split("function teamRootFor", 1)[1].split("\n}\n", 1)[0]
    assert "inferDataBaseDir(userWorkspaceRoot.value)" in helper
    assert "/team/" in helper
    assert '"/data' not in text and "'/data" not in text


def test_three_row_action_sites_get_team_aware_can_manage():
    """三处视图（移动端文件流 / 桌面表格 / 卡片）都要吃到团队权限判定。

    既有 `test_workspace_manage_delete_confirm_contract.py` 锁死这三处的表达式是
    `canManageItem(item)`，所以团队规则合进 `canManageItem`，而不是另起一个
    `canManageRow` 换掉模板表达式——否则那条既有契约会红。
    """
    text = _read(VIEW)
    assert text.count(':can-manage="canManageItem(item)"') == 3
    body = text.split("const canManageItem = (item: FsItem) => {", 1)[1].split("\n}", 1)[0]
    assert "isTeamEditable(item)" in body
    assert "isTeamReadonly(item)" in body


def test_readonly_team_files_keep_copy_to_my_workspace_entry():
    """只读团队条目的唯一「我要改它」出口是复制到我的目录，按钮由行操作渲染。"""
    view = _read(VIEW)
    rows = _read(ROW_ACTIONS)
    assert "allow-copy-to-workspace" in view or ":allow-copy-to-workspace" in view
    assert "allowCopyToWorkspace" in rows
    assert '"复制到我的目录"' in rows


def test_tree_sheet_is_a_bottom_sheet_not_a_new_navigator():
    text = _read(VIEW)
    sheet = text.split("mobileTreeSheetOpen", 1)[1]
    assert "items-end" in sheet.split("TeamSpaceTree", 1)[0]


def test_team_trash_is_recognised_by_trash_ui():
    """团队回收站必须被前端的「回收站语义」识别，否则 owner 在界面上无法还原/清空。

    后端在空间根为 owner/admin 追加 `<space>/.trash`，并在 `/fs/restore-entry`、
    `/fs/purge-entry`、`/fs/empty-trash` 支持团队路径；前端 `inTrash` 原先只认
    本人 `<user_root>/.trash`，团队 `.trash` 会被当普通目录渲染（没有恢复/永久删除，
    也没有清空按钮），文件只进不出。
    """
    text = _read(VIEW)
    assert "const inTrash = computed(() => Boolean(trashRootOfCurrentPath.value))" in text
    body = text.split("const isTrashRootItem = (item: FsItem) => {", 1)[1].split("\n}", 1)[0]
    assert "teamRootFor(activeTeamSpace.value)" in body
    assert "${teamRoot}/.trash" in body
    # 地址栏只把 ref 写进 `?ref=`；绝对路径与旧 token 必须走 `?path=`（§13.5 不变量 2）
    sync = text.split("const syncAddressToUrl = async (mode", 1)[1].split("\n}", 1)[0]
    assert "nextQuery.path = nextPath" in sync
    assert "nextQuery.ref = nextRef" in sync
