"""契约：工具输出截断后的「查看完整输出」入口，以及四项长度配置在配置页的形态。

背景：会话时间线里的工具输出受 ``tool_log_display_max_chars`` 限制（原写死 500，现默认 4000）。
超出部分此前在会话里**没有任何出口**——用户只能看到半截输出加一句「日志预览已截断」。
现在要求：

1. 被截断的工具卡给「查看完整输出」入口，抽屉里的纯 JSON 可一键格式化；
2. 抽屉内容来自审计轨迹（``step.tool_output``），不额外存一份；审计层 64KB 上限要如实标注；
3. 四个长度参数（展示 / 单条 / 清单 / 合计）在系统配置页都能改，且**只能输入数字**
   （填成 "4k" 会在后端回落默认值，表现为「改了没生效」，很难排查）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend" / "src" / "views" / "SystemConfig.vue"
TIMELINE = ROOT / "frontend" / "src" / "components" / "chat" / "ChatExecutionTimeline.vue"
DRAWER = ROOT / "frontend" / "src" / "components" / "chat" / "ToolOutputDrawer.vue"
EMBED = ROOT / "frontend" / "src" / "views" / "EmbedChat.vue"
MYSQL_MIGRATION = ROOT / "db-prod" / "V228-add-tool-result-limits.sql"
PG_MIGRATION = ROOT / "db-prod-pg" / "V127-add-tool-result-limits.sql"

CONFIG_KEYS = (
    "tool_log_display_max_chars",
    "tool_run_text_plain_max_chars",
    "tool_run_text_catalog_max_chars",
    "tool_run_text_total_max_chars",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


#: 每个键在「?」弹层里必须出现的独有措辞：只说「默认」是弱断言（整页到处都有这两个字），
#: 必须锚定到该键自己的讲解要点，否则讲解被删掉测试也照样绿。
EXPECTED_HELP_PHRASES = {
    "tool_log_display_max_chars": "不影响模型看到的内容",
    "tool_run_text_plain_max_chars": "下一轮追问",
    "tool_run_text_catalog_max_chars": "没有这个东西",
    "tool_run_text_total_max_chars": "另有 N 条工具结果因上下文长度未保留",
}


@pytest.mark.parametrize("key", CONFIG_KEYS)
def test_config_page_explains_each_key(key: str):
    """配置页要有「?」弹层的详细讲解 + 行内一句话说明。"""
    page = _read(SYSTEM_CONFIG)
    assert f"'{key}'" in page, f"{key} 在配置页没有任何说明，管理员不知道该填多少"
    assert f"{key}:" in page
    assert EXPECTED_HELP_PHRASES[key] in page, f"{key} 的弹层讲解缺少关键结论"


def test_compaction_budget_help_is_actionable():
    """压缩摘录上限的弹层要讲清「单条配额 = 总量 ÷ 8」这类可操作结论。

    原先这里只有一句「默认 1200，过大会挤占新对话空间」——管理员看完仍然不知道
    调大调小各自会发生什么，只能靠猜。
    """
    page = _read(SYSTEM_CONFIG)
    assert "÷ 8" in page
    assert "每条约 500 字符" in page
    # 还要讲清「改动什么时候生效」，否则管理员会以为要重启
    assert "下一轮对话即生效" in page


def test_config_page_states_valid_range():
    """越界值会被后端收到边界值：页面必须写明范围，否则「填 100 却没变化」无从解释。"""
    page = _read(SYSTEM_CONFIG)
    assert "200 ~ 320000" in page


def test_config_page_restricts_numeric_input():
    """四项都是字符数：输入框必须拦非数字，并给常用档位。"""
    page = _read(SYSTEM_CONFIG)
    assert "TOOL_LIMIT_PRESETS" in page
    for key in CONFIG_KEYS:
        assert key in page
    # 纯数字拦截：按键与粘贴两条路径都要挡住
    assert "preventDefault()" in page and "replace(/\\D/g, '')" in page


def test_timeline_offers_full_output_entry():
    """被截断的工具卡必须有入口。

    具体判定与文案在 ``TimelineFullOutputLink``（5 个 details 渲染分支共用），
    逐分支覆盖由 ``test_tool_full_output_wiring_contract`` 负责；这里只锁「时间线确实接了」。
    """
    timeline = _read(TIMELINE)
    assert "TimelineFullOutputLink" in timeline
    assert "viewToolOutput" in timeline

    link = (ROOT / "frontend" / "src" / "components" / "chat" / "TimelineFullOutputLink.vue").read_text(
        encoding="utf-8"
    )
    assert "查看完整输出" in link
    # 历史会话没有 details_truncated 字段，靠截断标记文本兜底
    assert "[日志预览已截断]" in link


def test_drawer_supports_json_formatting_and_audit_limit():
    drawer = _read(DRAWER)
    assert "格式化 JSON" in drawer
    assert "审计层 64KB" in drawer, "超审计上限时必须如实说明，不能假装完整"
    assert "复制全部" in drawer


def test_embed_chat_wires_drawer():
    chat = _read(EMBED)
    agent_msg = _read(ROOT / "frontend" / "src" / "components" / "embed" / "EmbedAgentMessage.vue")
    citations = _read(ROOT / "frontend" / "src" / "composables" / "embed" / "useEmbedCitationsAndPreview.ts")
    assert "ToolOutputDrawer" in chat
    assert "useEmbedCitationsAndPreview(" in chat
    assert "view-tool-output" in chat
    assert '@view-tool-output="openToolOutputDrawer(msg, $event)"' in chat
    assert '@view-tool-output="emit(\'view-tool-output\', $event)"' in agent_msg
    assert "/api/v1/chat/logs/" in citations, "完整输出应回查审计轨迹，而不是塞进 SSE"


@pytest.mark.parametrize("migration", [MYSQL_MIGRATION, PG_MIGRATION])
def test_migrations_seed_the_keys(migration: Path):
    sql = _read(migration)
    for key in CONFIG_KEYS:
        assert key in sql, f"{migration.name} 缺少 {key}，配置页不会显示"
    # 压缩摘录预算只在仍是初始默认值时才升级，不能覆盖管理员手工调过的值
    assert "agent_context_compaction_max_chars" in sql
    assert "'1200'" in sql


HARD_MAX_KEY = "tool_result_hard_max_chars"
TOKEN_LIMIT_KEY = "agentscope_tool_result_limit"
CONFIG_SCHEMA = ROOT / "frontend" / "src" / "constants" / "configSchema.ts"


def test_hard_max_config_is_wired_into_schema_and_page():
    """新区必须登记到「工具结果配额」分区，并有标题、说明与专属范围。"""
    schema = _read(CONFIG_SCHEMA)
    assert f"'{HARD_MAX_KEY}'" in schema
    assert "平台侧工具结果字符兜底上限" in schema
    page = _read(SYSTEM_CONFIG)
    assert HARD_MAX_KEY in page
    assert f"{HARD_MAX_KEY}: [" in page
    assert "256k 字" in page
    assert "1000k 字 (推荐)" in page
    assert "2000k 字" in page
    assert "200 ~ 10000k" in page
    assert "65536 token" in page
    assert "不由本项控制" in page
    assert "工作区文件" in page


def test_hard_max_default_label_uses_k():
    page = _read(SYSTEM_CONFIG)
    fn = page.split("const configDefaultLabel", 1)[1].split("const isConfigItemNonDefault", 1)[0]
    assert HARD_MAX_KEY in fn
    assert "/ 1000" in fn
    assert TOKEN_LIMIT_KEY in fn
    assert "/ 1024" in fn


RESULT_LIMITS_MYSQL = ROOT / "db-prod" / "V236-add-tool-result-hard-max.sql"
RESULT_LIMITS_PG = ROOT / "db-prod-pg" / "V134-add-tool-result-hard-max.sql"


@pytest.mark.parametrize(
    ("migration", "idempotent_clause"),
    [
        (RESULT_LIMITS_MYSQL, "INSERT IGNORE"),
        (RESULT_LIMITS_PG, 'ON CONFLICT ("key") DO NOTHING'),
    ],
)
def test_tool_result_limit_migrations_seed_both_keys(migration: Path, idempotent_clause: str):
    sql = _read(migration)
    assert HARD_MAX_KEY in sql
    assert TOKEN_LIMIT_KEY in sql
    assert "1000000" in sql
    assert "65536" in sql
    assert "agent_context" in sql
    assert idempotent_clause in sql


def test_tool_result_limit_migrations_are_not_split_again():
    assert not (ROOT / "db-prod" / "V237-add-agentscope-tool-result-limit.sql").exists()
    assert not (ROOT / "db-prod-pg" / "V135-add-agentscope-tool-result-limit.sql").exists()


def test_agentscope_token_limit_is_registered_before_platform_hard_cap():
    schema = _read(CONFIG_SCHEMA)
    assert f"'{TOKEN_LIMIT_KEY}'" in schema
    assert "AgentScope 单条工具结果 token 上限" in schema
    section = next(line for line in schema.splitlines() if "id: '工具结果配额'" in line)
    assert section.index(TOKEN_LIMIT_KEY) < section.index(HARD_MAX_KEY)

    page = _read(SYSTEM_CONFIG)
    block = page.split("if (category === 'agent_context')", 1)[1].split(
        "if (category === 'general')", 1
    )[0]
    assert f"'{TOKEN_LIMIT_KEY}'" in block
    assert block.index(f"'{TOKEN_LIMIT_KEY}'") < block.index(f"'{HARD_MAX_KEY}'")


def test_agentscope_token_limit_uses_token_unit_and_k_presets():
    page = _read(SYSTEM_CONFIG)
    assert "16k token" in page
    assert "32k token" in page
    assert "64k token (推荐)" in page
    assert "1k ~ 1000k" in page
    assert "TOOL_LIMIT_UNITS" in page
    assert "toolLimitUnitText" in page


def test_section_hint_explains_token_and_char_limit_order():
    schema = _read(CONFIG_SCHEMA)
    page = _read(SYSTEM_CONFIG)
    assert "cfgSection.hint" in page
    assert "先按字符截断" in schema
    assert "再按" in schema
    assert "平台侧工具结果字符兜底上限" in schema
    assert "AgentScope 单条工具结果 token 上限" in schema
