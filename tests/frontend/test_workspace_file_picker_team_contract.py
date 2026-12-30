"""`@` 文件选择面板支持团队空间的契约（方案 A）。

**这个功能后端早就支持了**，缺的是可理解性——实测确认（临时探针，已删）：

- `get_allowed_fs_roots()` 含团队根，所以 `/fs/search`（不带 path）**已经会命中**团队文件，
  并按 ACL 过滤，返回 `ref=team/<space_id>/...`；
- `/fs/list`（虚拟根）**已经会列出** `team` 目录，`/fs/list?path=<team根>` 也能列。

问题全在可读性：条目名叫 `team`、点进去是一串 slug、没有读写标识、搜索命中不知道来源。

现在的做法是**不改后端**，只把已经能用的变成能懂的：
1. 虚拟根里的 `team` 条目隐藏，不再作为目录混进「我的目录」；
2. 顶部用「我的目录 / 团队空间」两个 tab 分开两套范围；
3. 「团队空间」tab 先列**空间名**（带可编辑/只读徽标），不出现 slug；
4. 进空间后复用现有目录浏览（`<teamRoot>/<slug>` 作 path）；
5. 搜索命中的团队文件加「团队 · 空间名」来源标签。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PICKER = ROOT / "frontend" / "src" / "components" / "embed" / "WorkspaceFilePicker.vue"


def _src() -> str:
    return PICKER.read_text(encoding="utf-8")


def test_team_root_entry_is_hidden_and_presented_as_a_tab():
    """`team` 是内部根：路径留着当基准，本身不显示给用户。"""
    src = _src()
    # 判据本体抽到了 `@/utils/workspaceTeamRoot`（聊天抽屉也要摘同一条内部目录，
    # 两处必须一份口径）。组件里保留同名薄包装，调用点不变。
    assert "const isTeamRootItem = (item: FileItem) =>" in src
    assert 'import { isTeamRootEntry } from "@/utils/workspaceTeamRoot"' in src
    # 判据的三个条件：目录 + 没有 ref + basename 是 team（只看名字会误伤真实的 team 目录）
    verdict = (ROOT / "frontend" / "src" / "utils" / "workspaceTeamRoot.ts").read_text(encoding="utf-8")
    assert "export function isTeamRootEntry(" in verdict
    assert "!item.is_dir" in verdict
    assert "if (item.ref) return false" in verdict
    assert "=== 'team'" in verdict
    # 从虚拟根列表里摘掉，同时记下 teamRoot 供拼 `<teamRoot>/<slug>` 用；
    # 元数据与 dirCache("") 始终落盘，仅在非搜索态且序号一致时写 items.value
    assert "const rootVisibleItems = rawItems.filter((item) => !isTeamRootItem(item));" in src
    assert 'dirCache.set("", rootVisibleItems);' in src
    assert "teamRoot.value = teamEntry.path.replace(" in src
    # 不再把「团队空间」作为一行文件夹混进我的目录，改由顶部 tab 承载。
    assert 'const activeTab = ref<"workspace" | "team">("workspace")' in src
    assert 'role="tablist"' in src
    assert '>我的目录</button>' in src
    assert "switchTab('team')" in src
    assert ':disabled="!teamRoot"' in src
    assert "teamEntry: true" not in src
    assert 'name: "团队空间"' not in src


def test_entering_team_space_lists_space_names_not_slugs():
    """点「团队空间」先出空间名列表，而不是 slug。"""
    src = _src()
    assert "const spaceListMode = ref(false)" in src
    enter_body = src.split("const enterSpaceList = async () => {", 1)[1].split("\n};", 1)[0]
    assert "await loadTeamSpaces()" in enter_body
    assert "spaceListMode.value = true" in enter_body
    assert 'activeTab.value = "team"' in enter_body
    # 先把视图切到团队列表再等空间数据，避免 await 窗口里团队 tab 下仍显示我的目录旧条目。
    assert enter_body.index("spaceListMode.value = true") < enter_body.index("await loadTeamSpaces()")
    assert "loading.value = teamSpaces.value.length === 0" in enter_body

    # 列表行的 name 用 space.name；slug 只在拼 path 时出现
    rows_body = src.split("const rows = computed<PickerRow[]>(() => {", 1)[1].split("\n});", 1)[0]
    # 取 spaceListMode 分支的整段 map（用「源标签」那行做结束边界，避免被内层 } 截断）
    space_branch = rows_body.split("if (spaceListMode.value", 1)[1].split("if (isSearching.value)", 1)[0]
    assert "name: space.name" in space_branch, "空间列表行必须显示空间名"
    assert "path: `${teamRoot.value}/${space.slug}`" in space_branch
    # 权限徽标数据
    assert "permission: space.my_permission ?? null" in space_branch


def test_space_rows_show_permission_badge():
    src = _src()
    assert 'v-if="spaceListMode && !isSearching && row.permission"' in src
    assert "可编辑" in src and "只读" in src


def test_team_spaces_loading_is_deduplicated():
    """根列表与团队 tab 可能同时触发加载，在途请求要复用，失败也不能清掉成功结果。"""
    src = _src()
    body = src.split("const loadTeamSpaces = async () => {", 1)[1].split("\n};", 1)[0]
    assert "let teamSpacesPromise: Promise<void> | null = null;" in src
    assert "if (!teamSpacesPromise) {" in body
    assert "teamSpacesPromise = (async () => {" in body
    assert "teamSpaces.value = await listTeamSpaces()" in body
    assert "await teamSpacesPromise;" in body


def test_picking_a_space_enters_it_and_breadcrumb_uses_space_name():
    src = _src()
    enter_body = src.split("const enterSpace = (space: TeamSpace) => {", 1)[1].split("\n};", 1)[0]
    assert "activeSpace.value = space" in enter_body
    assert 'activeTab.value = "team"' in enter_body
    # 面包屑第一段是空间名，path 才是 `<teamRoot>/<slug>`
    assert "breadcrumbs.value = [{ name: space.name, path: `${teamRoot.value}/${space.slug}` }]" in enter_body
    # 目录浏览完全复用（同一个 loadDir），不另造一套
    assert "void loadDir(`${teamRoot.value}/${space.slug}`)" in enter_body


def test_enter_dir_row_routes_space_entries_into_the_space():
    src = _src()
    enter_body = src.split("const enterDirRow = (row: PickerRow) => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert "teamEntry" not in enter_body
    assert "if (spaceListMode.value && !isSearching.value) {" in enter_body
    assert "enterSpace(space)" in enter_body


def test_search_results_label_team_files_with_their_space_name():
    """搜索命中的团队文件要能看出属于哪个空间。"""
    src = _src()
    assert "const sourceLabelOf = (item: FileItem): string | undefined =>" in src
    label_body = src.split("const sourceLabelOf = (item: FileItem): string | undefined => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert "item.team_space_id" in label_body
    assert "团队 ·" in label_body
    # 模板渲染这个标签
    assert "row.sourceLabel" in src
    # 没进过团队入口也要能出标签：命中团队条目时按需补拉空间列表
    search_body = src.split("const runSearch = async (query: string) => {", 1)[1].split("\n};", 1)[0]
    assert "items.value.some((item) => item.team_space_id)" in search_body
    assert "void loadTeamSpaces()" in search_body


def test_search_scope_follows_active_tab():
    """搜索不能跨 tab 混结果：团队 tab 只出团队项，我的目录 tab 过滤团队项。"""
    src = _src()
    search_body = src.split("const runSearch = async (query: string) => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert "const scope = activeTab.value;" in search_body
    assert "scope === \"team\" ? SEARCH_MAX : SEARCH_FETCH_MAX" in search_body
    assert 'if (scope === "team" && teamRoot.value) params.path = teamRoot.value' in search_body
    assert "const isTeamFileItem = (item: FileItem) =>" in src
    assert 'String(item.ref || "").startsWith("team/")' in src
    assert "resultItems = resultItems.filter(isTeamFileItem);" in search_body
    assert "resultItems = resultItems.filter((item) => !isTeamFileItem(item));" in search_body


def test_tabs_switch_between_workspace_and_team_roots():
    """两个 tab 各自回到自己的根：我的目录根 / 团队空间列表。"""
    src = _src()
    switch_body = src.split('const switchTab = (tab: "workspace" | "team") => {', 1)[1].split(
        "\n};", 1
    )[0]
    assert 'if (tab === "team" && !teamRoot.value) return;' in switch_body
    assert 'if (tab === "team")' in switch_body
    assert "void enterSpaceList()" in switch_body
    assert "goToCrumb(-1)" in switch_body
    crumb_body = src.split("const goToCrumb = (index: number) => {", 1)[1].split("\n};", 1)[0]
    assert 'if (index < 0 && activeTab.value === "team")' in crumb_body
    assert "void enterSpaceList()" in crumb_body
    assert "spaceListMode.value = false" in crumb_body
    assert 'items.value = dirCache.get("") ?? []' in crumb_body
    # 面包屑根按钮要跟随 tab，否则团队目录里还写「工作区」会让用户误点回错根。
    assert 'activeTab === "team" ? "团队空间" : "我的目录"' in src


def test_footer_and_empty_state_cover_the_space_list_layer():
    src = _src()
    footer = src.split("const footerLabel = computed(() => {", 1)[1].split("\n});", 1)[0]
    assert "spaceListMode.value" in footer
    assert "个团队空间" in footer
    assert 'v-else-if="spaceListMode">你还没有可访问的团队空间' in src


def test_selected_team_file_still_emits_absolute_path_for_mounting():
    """选中团队文件时 emit 的仍是绝对 path（挂载到输入框用它），展示用 name。

    团队文件的 AI 可读性由后端 `validate_safe_path` 的团队闸门 + 会话预热的快照保证，
    这里只负责把路径交出去。
    """
    src = _src()
    pick_body = src.split("const pickRow = (row: PickerRow) => {", 1)[1].split("\n};", 1)[0]
    assert 'type: "local_file"' in pick_body
    assert 'type: "local_dir"' in pick_body, "目录也走同一条挂载通道（local_dir）"
    assert "path: row.path" in pick_body
    assert "name: row.name" in pick_body
