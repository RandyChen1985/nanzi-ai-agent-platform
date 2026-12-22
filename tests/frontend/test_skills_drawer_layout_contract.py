"""契约：技能详情抽屉给右侧文件树留出足够宽度。

用户截图反馈：SKILL.md 左侧编辑器占 1.8 份，文件树只占 1 份，文件树里的
文件名被压成 ``dm...``，大小还会折行。这里钉住桌面分栏的比例、抽屉宽度，
以及文件大小/时间的单行约束，避免回退到同样拥挤的布局。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS_VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"
FILE_TREE = ROOT / "frontend/src/components/SkillFileTree.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_skill_drawer_gives_right_file_pane_more_width():
    source = _read(SKILLS_VIEW)

    assert "w-screen max-w-7xl bg-white shadow-2xl" in source, (
        "桌面宽屏下详情抽屉应放宽到 max-w-7xl，让左右两栏都拿到更多空间"
    )
    assert "lg:flex-[1.35]" in source, (
        "左侧编辑器与右侧文件树应按 1.35:1 分栏（右侧约 43%，原 1.8:1 仅约 36%）"
    )
    assert "lg:flex-[1.8]" not in source, "旧的 1.8:1 分栏会让文件树继续被压窄"

    # 两侧都要允许在 flex 容器内收缩到内容最小宽度以下，否则长文件名会把右栏顶宽。
    left_start = source.index("lg:flex-[1.35]")
    left_class = source[source.rfind("class=", 0, left_start):left_start + 400]
    assert "min-w-0" in left_class
    right_comment = source.index("右侧：文件资产与脚本上传")
    right_block = source[right_comment:right_comment + 600]
    assert "min-w-0" in right_block


def test_file_tree_metadata_stays_on_one_line():
    source = _read(FILE_TREE)

    assert "text-gray-400 font-normal shrink-0 whitespace-nowrap\">({{ formatSize(node.size) }})" in source, (
        "文件大小不应被压缩换行（截图里的 (148.5 KB) 被拆成两行）"
    )
    assert source.count("text-[10px] text-gray-400 font-normal shrink-0 whitespace-nowrap") >= 2, (
        "文件与目录的修改时间都应保持单行，不再折行抢文件名宽度"
    )
