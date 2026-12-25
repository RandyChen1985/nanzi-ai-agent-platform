"""被禁技能「已选中仍可取消」的样式与 tooltip 契约。

TaskPromptComposer 与 ResourceScopeModal 里，已选的被禁技能点击后确实能取消勾选
（``isSkillOptionLocked`` 只锁「被禁且未选中」），但样式与 title 曾继续按
``isSkillForbidden`` 判断，于是已选项仍显示 cursor-not-allowed 和
「已禁用，无法勾选」。这里钉住：置灰与「无法勾选」只作用于真正锁定的项，
已选被禁项要有可点击外观，并提示可以取消勾选。
"""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TASK_COMPOSER = ROOT / "frontend/src/components/task/TaskPromptComposer.vue"
RESOURCE_MODAL = ROOT / "frontend/src/components/embed/ResourceScopeModal.vue"
AGENT_VERSION_EDITOR = (
    ROOT / "frontend/src/components/agent/AgentVersionEditorDrawer.vue"
)
SELECTED_HINT = "已禁用，已选中，点击可取消勾选"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _compact(source: str) -> str:
    return re.sub(r"\s+", " ", source)


def _between(source: str, start: str, end: str) -> str:
    assert start in source, f"未找到锚点：{start}"
    assert end in source, f"未找到锚点：{end}"
    return source[source.index(start) : source.index(end, source.index(start))]


def test_task_prompt_composer_selected_forbidden_skill_stays_clickable_and_says_so():
    source = _read(TASK_COMPOSER)
    compact = _compact(source)

    assert (
        "isSkillOptionLocked(item) ? 'opacity-60 cursor-not-allowed' : 'hover:bg-gray-50'"
        in compact
    ), "置灰 / 禁用指针只能绑在 isSkillOptionLocked（被禁且未选中）上"
    assert "isSkillForbidden(item) ? 'opacity-60 cursor-not-allowed'" not in compact, (
        "已选被禁技能仍可取消，不能只按 isSkillForbidden 显示成不可点"
    )

    assert ':title="skillOptionTitle(item)"' in source
    helper = _compact(
        _between(source, "const skillOptionTitle =", "const mcpGroupSelectionState =")
    )
    assert "if (!isSkillForbidden(item)) return undefined" in helper
    assert "isSkillOptionLocked(item)" in helper
    assert "forbiddenSkillReason(item, '勾选')" in helper, "真正锁定时才写「无法勾选」"
    assert SELECTED_HINT in helper, "已选被禁项要提示可以取消勾选"


def test_resource_scope_modal_selected_forbidden_skill_stays_clickable_and_says_so():
    source = _read(RESOURCE_MODAL)
    compact = _compact(source)

    assert (
        "isSkillOptionLocked(option) ? 'opacity-60 cursor-not-allowed' : "
        "optionSelected(group.key, option) ? "
        "'bg-primary/5 dark:bg-primary/10 border-primary/20' : "
        "'hover:bg-gray-50 dark:hover:bg-gray-700/60'"
        in compact
    ), "置灰只能绑在 isSkillOptionLocked；已选被禁项仍要显示选中态与可点 hover"
    assert "isSkillForbidden(option) ? 'opacity-60 cursor-not-allowed'" not in compact, (
        "已选被禁技能仍可取消，不能只按 isSkillForbidden 显示成不可点"
    )

    assert ':title="skillOptionTitle(option)"' in source
    helper = _compact(
        _between(source, "const skillOptionTitle =", "const skillsForActiveScope = computed")
    )
    assert "if (!isSkillForbidden(option)) return undefined" in helper
    assert "isSkillOptionLocked(option)" in helper
    assert "forbiddenSkillReason(option, '勾选')" in helper, "真正锁定时才写「无法勾选」"
    assert SELECTED_HINT in helper, "已选被禁项要提示可以取消勾选"


def test_agent_version_editor_selected_forbidden_skill_title_allows_deselect():
    source = _read(AGENT_VERSION_EDITOR)
    assert ':title="skillCardTitle(skill)"' in source
    helper = _compact(
        _between(source, "const skillCardTitle =", "const activeSkillScope =")
    )
    assert "if (isSkillForbidden(skill))" in helper
    assert "isSkillLocked(skill)" in helper
    assert "forbiddenSkillReason(skill, '勾选')" in helper
    assert SELECTED_HINT in helper
    assert "该技能已停用；取消勾选并保存即可从白名单移除" in helper
