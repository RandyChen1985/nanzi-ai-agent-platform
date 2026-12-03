"""智能体中心页头状态胶囊的契约。

用户反馈：标题下固定挂一行「待完善 0 · 审核中 0 · 已停用 0」，三项全 0 也照样占一行，
像一串没用的数字。定稿方案（原型 ``prototypes/2026-12-01-agent-header-status.html`` 方案 A）：
压成标题行内的胶囊，对应计数为 0 时整颗不渲染；有值时点一下直接应用筛选。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/AgentManagement.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _title_row(source: str) -> str:
    """标题行容器（标题 + 共 N 个 + ? + 状态胶囊）的模板片段。"""
    start = source.index('class="flex flex-wrap items-center gap-x-2.5 gap-y-1"')
    return source[start : source.index("</div>", start)]


def test_header_status_lives_in_the_title_row_as_capsules():
    row = _title_row(_read(PAGE))
    for label in ("待完善", "审核中", "已停用"):
        assert label in row, f"「{label}」胶囊应在标题行内"
    # 旧的一整行摘要必须消失：它不看计数，永远占一行
    source = _read(PAGE)
    assert "状态摘要替代两条警示条里的「有多少」" not in source
    assert (
        'class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500"'
        not in source
    ), "标题下那行固定摘要应已删除"


def test_capsule_only_renders_when_its_count_is_non_zero():
    source = _read(PAGE)
    for count in ("unreadyCount", "reviewCount", "disabledCount"):
        # 审核中那颗还叠了 canReviewSystem，所以只钉「计数 > 0」这个前提
        assert f"{count} > 0" in source, f"{count} 为 0 时不该渲染，否则又是「0 · 0 · 0」"


def test_capsules_are_shortcuts_into_the_existing_filters():
    row = _title_row(_read(PAGE))
    assert "readinessFilter = 'unready'" in row, "待完善胶囊要落到就绪度筛选"
    assert "statusFilter = 'disabled'" in row, "已停用胶囊要落到状态筛选"
    # 审核中没有独立筛选维度：管理员点开「发布审核」抽屉，普通用户那块是只读 span
    assert "openSystemReview" in row


def test_capsules_only_render_where_the_list_filters_work():
    """分享 / 分配视图没有这套筛选，胶囊点了不会有反应——整组只在列表视图渲染。"""
    row = _title_row(_read(PAGE))
    assert "workspaceTab === 'mine' || workspaceTab === 'all'" in row
