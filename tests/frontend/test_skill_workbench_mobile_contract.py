"""技能工作台的移动端可用性契约。

窄屏（<768px）既没有 hover，也没有足够横向空间：顶部四个 tab 会被压成逐字换行，
卡片上的「导出 / 重命名 / 删除」因为 ``opacity-0 + group-hover`` 在触屏上永远不可见。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS_VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_workspace_tabs_scroll_horizontally_on_mobile():
    source = _read(SKILLS_VIEW)
    tab_block = source.split("<!-- Scope Tab 切换", 1)[1].split("<!-- 已发布 / 下架管理面板", 1)[0]
    assert "overflow-x-auto" in tab_block, "tab 容器必须可横向滚动"
    assert "whitespace-nowrap" in tab_block, "tab 文字不允许逐字换行"
    # 四个 tab 按钮都要 shrink-0，否则仍会被压缩换行
    assert tab_block.count("shrink-0") >= 4


def test_card_actions_are_visible_without_hover_on_touch():
    source = _read(SKILLS_VIEW)
    # 四个动作已收进「⋯」：⋯ 必须在触屏常显，桌面才靠 hover 显现
    assert (
        "opacity-100 transition-all hover:bg-gray-100 hover:text-gray-600 "
        "md:opacity-0 md:group-hover:opacity-100"
    ) in source
    # 菜单项本身不能接 opacity-0 / group-hover，否则触屏点了也看不见
    menu_block = source.split('<!-- 卡片「⋯」操作菜单 -->', 1)[1].split('<SkillShareDialog', 1)[0]
    assert "opacity-0" not in menu_block
    assert "group-hover" not in menu_block


def test_create_button_follows_the_stats_button():
    """新建放在工具栏、统计按钮之后，且不在可滚动容器里。

    两条约束同时成立才算对：
    - 位置：排在统计后面，不再占页头右侧；
    - 结构：它必须待在那个 overflow-x-auto 容器之外——
      新建的下拉菜单是 absolute 定位，被滚动容器包住就会被裁掉，
      点开看起来毫无反应（智能体中心踩过一次同样的坑）。
    """
    source = _read(SKILLS_VIEW)

    header = source.split("<!-- Header：只剩标题与说明入口", 1)[1]
    header = header.split("<!-- 技能工作台全生命周期指引横幅", 1)[0]
    assert "openCreateModal" not in header, "新建不该再占页头"

    toolbar = source.split("<!-- 排序 / 视图 / 统计 留在可滑区", 1)[1]
    toolbar = toolbar.split("<!-- 业务分组页签", 1)[0]
    stats_at = toolbar.index("openStatsModal")
    create_at = toolbar.index("openCreateModal")
    assert create_at > stats_at, "新建必须在统计按钮之后"

    # 可滑区必须在新建之前就闭合：统计按钮之后第一个 </div> 就是它的闭合
    strip_close = toolbar.index("</div>", toolbar.index("openStatsModal"))
    assert strip_close < create_at, (
        "可滑区容器应该在新建之前闭合，否则新建的下拉菜单会被 overflow 裁掉"
    )
    # 只认主按钮（下拉里的「空白新建」带括号，不算第二个入口）
    assert toolbar.count('@click="openCreateModal"') == 1


def test_refresh_button_sits_between_stats_and_create():
    """刷新排在统计之后、新建之前。

    技能本体是磁盘上的目录 + ``SKILL.md``，AI 对话 / ``git pull`` / 外部编辑器改完之后
    前端收不到任何通知，列表与文件树只能靠这个入口主动重取。
    """
    source = _read(SKILLS_VIEW)
    toolbar = source.split("<!-- 排序 / 视图 / 统计 留在可滑区", 1)[1]
    toolbar = toolbar.split("<!-- 业务分组页签", 1)[0]
    stats_at = toolbar.index("openStatsModal")
    refresh_at = toolbar.index("refreshSkillLists")
    create_at = toolbar.index("openCreateModal")
    assert stats_at < refresh_at < create_at, "刷新要夹在统计与新建之间"

    handler = source.split("const refreshSkillLists", 1)[1].split("\n}\n", 1)[0]
    assert "refreshingList" in handler, "刷新必须防重入"
    # 旧实现无条件 `preserveEditing: true`；现在按脏态判定，语义更强——有未保存改动时保编辑态，
    # 没有改动时顺便把磁盘最新正文同步进来。`skipIfDirty` 守的是「请求在途期间用户才开始编辑」
    # 这个窗口，两者缺一都会把编辑区内容冲掉。
    assert "preserveEditing: hasUnsavedChanges.value" in handler, "刷新不能冲掉编辑区里未保存的内容"
    assert "skipIfDirty: true" in handler, "请求在途期间开始编辑也不得被回写覆盖"


def test_refresh_button_is_icon_only():
    """刷新只留图标：工具栏已经很挤，文字交给 title / aria-label。"""
    source = _read(SKILLS_VIEW)
    start = source.index('aria-label="刷新技能列表"')
    tag = source[source.rindex("<button", 0, start) : start]
    assert "h-9 w-9" in tag, "方形图标按钮，与旁边的统计按钮同款"
    body = source[start : source.index("</button>", start)]
    assert "<svg" in body, "图标要在"
    assert "span" not in body, "按钮里不能再有可见文字"


def test_create_button_label_is_plain_new():
    """主操作文案统一为「新建」：桌面与窄屏一致，不再跟一个多余的「技能」。

    工具栏本身就处在技能工作台里，标题、页签、卡片都在说技能，
    按钮再补「技能」既重复又把按钮撑宽。作用域提示仍由后面的「个人 / 平台」徽章承担。
    """
    source = _read(SKILLS_VIEW)
    toolbar = source.split("<!-- 排序 / 视图 / 统计 留在可滑区", 1)[1]
    toolbar = toolbar.split("<!-- 业务分组页签", 1)[0]
    main_button = toolbar.split('@click="openCreateModal"', 1)[1].split("</button>", 1)[0]
    assert "新建" in main_button
    assert "技能" not in main_button
    assert "sm:inline" not in main_button, "文案不再需要按断点显隐"


def test_list_view_keeps_only_config_and_more_menu():
    """列表视图行操作与卡片对齐：外面只留「配置 / 查看」，其余收进「⋯」。

    此前列表里只有 分享 / 配置 / 删除，个人技能的「提交新版本」在列表视图完全不可达。
    """
    source = _read(SKILLS_VIEW)
    table = source.split("<!-- 列表视图 -->", 1)[1]
    table = table.split("<!-- 技能工作台设计规范与全流程指引 Modal", 1)[0]
    assert "openActionMenu($event, skill)" in table, "列表行必须有「⋯」入口"
    for leaked in ("openShareDialog", "withdrawSkillPublication", "deleteSkill(skill.id)"):
        assert leaked not in table, f"{leaked} 应已收进「⋯」菜单，不再外露"


def test_more_menu_carries_publication_actions():
    """「⋯」菜单带上个人技能的提交 / 撤销审核，列表与卡片才有同一个入口。"""
    source = _read(SKILLS_VIEW)
    menu = source.split('<!-- 卡片「⋯」操作菜单 -->', 1)[1].split('<SkillShareDialog', 1)[0]
    assert "runSkillAction('submit')" in menu
    assert "runSkillAction('withdraw')" in menu
    assert "skillPublicationActionLabel(" in menu, "菜单文案要与卡片按钮同一口径"
