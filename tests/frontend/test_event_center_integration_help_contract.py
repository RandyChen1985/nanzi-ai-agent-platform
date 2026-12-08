"""事件中心帮助与 Markdown 新建迎宾体验契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "frontend/src/utils/eventIntegrationGuide.ts"
TEMPLATES = ROOT / "frontend/src/utils/eventSourceMdTemplates.ts"
DRAWER = ROOT / "frontend/src/components/events/EventCenterOpsHelpDrawer.vue"
SOURCES = ROOT / "frontend/src/views/EventSources.vue"
DETAIL = ROOT / "frontend/src/views/EventSourceDetail.vue"
READABLE = ROOT / "app/services/events/source_md_ai.py"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_integration_guide_builder_covers_ingest_and_outcome():
    src = _read(GUIDE)
    assert "buildGenericIntegrationMarkdown" in src
    assert "buildSourceIntegrationMarkdown" in src
    assert "SOURCE_SECRET_PLACEHOLDER" in src
    assert "/api/v1/events/in/" in src
    assert "/api/v1/events/" in src
    assert "不提供主动回调" in src or "不主动回调" in src
    assert "runs[].output" in src
    assert "runs[].ext" in src
    assert "Authorization: Bearer" in src
    # 密钥不得以明文示例写入（占位符除外）
    assert "whsec_" not in src
    assert "IP 策略" in src
    assert "0.0.0.0" in src
    assert "403" in src
    # V1 对外状态须对齐 build_event_outcome（无 claimed；dispatching→running）
    assert "state: 'queued'" in src or 'state: "queued"' in src
    assert "state: 'running'" in src or 'state: "running"' in src
    assert "state: 'paused'" in src or 'state: "paused"' in src
    assert "state: 'done'" in src or 'state: "done"' in src
    assert "state: 'cancelled'" in src or 'state: "cancelled"' in src
    assert "state: 'claimed'" not in src and 'state: "claimed"' not in src
    assert "state: 'dispatching'" not in src and 'state: "dispatching"' not in src
    assert "openssl dgst -sha256 -hmac" in src
    assert "print $NF" in src  # macOS stdin 裸 hex 兼容
    assert "来源 IP 未在允许范围内" in src
    assert "0.0.0.0/0" in src  # FAQ 明确勿写成 CIDR
    assert "event_id" in src
    # 文档占位 URL 不得被 encodeURIComponent 弄脏
    assert "docsOutcomePath" in src or "docsOutcomeUrl" in src
    assert "%3Cevent_id%3E" not in src
    assert "buildOutcomeUrl(EVENT_ID_PLACEHOLDER" not in src
    assert "buildOutcomePath(EVENT_ID_PLACEHOLDER" not in src
    assert "/api/v1/events/<event_id>" in src
    assert "/api/v1/events/{event}" not in src


def test_ops_help_setup_mentions_ip_and_done_output():
    drawer = _read(DRAWER)
    assert "IP 策略" in drawer or "IP" in drawer
    assert "0.0.0.0" in drawer
    assert "done" in drawer
    assert "output" in drawer


def test_ops_help_drawer_dual_tabs_and_readable_docs():
    drawer = _read(DRAWER)
    # 对接说明含 curl/脚本，侧栏不宜再用 max-w-lg（512）
    assert "max-w-2xl" in drawer
    assert ">帮助<" in drawer.replace(" ", "") or "帮助" in drawer
    assert "把对方系统的回调接到这里" in drawer
    assert "我怎么配" in drawer
    assert "给对方看的对接说明" in drawer
    assert "配置 Markdown" in drawer
    assert "对接说明" in drawer
    assert "buildGenericIntegrationMarkdown" in drawer
    assert "buildSourceIntegrationMarkdown" in drawer
    assert "docsMarkdown" in drawer
    assert "docsHtml" in drawer
    assert "renderMarkdown" in drawer
    assert 'v-html="docsHtml"' in drawer
    assert "markdown-body" in drawer
    assert "复制对接说明" in drawer
    assert "create-template" in drawer
    # 正文用网页 Markdown 渲染，不再把 docsMarkdown 塞进等宽 <pre>
    assert "{{ docsMarkdown }}" not in drawer
    # 不再用内部元话语堆六个编号导出按钮
    assert "导出通用对接手册" not in drawer
    assert "导出本源对接文档" not in drawer
    assert "平台操作帮助" not in drawer


def test_workbench_toolbar_only_help_and_create():
    sources = _read(SOURCES)
    assert "EventCenterOpsHelpDrawer" in sources
    assert "showOpsHelp" in sources
    assert ">帮助<" in sources.replace(" ", "") or "\n          帮助\n" in sources
    assert "新建来源" in sources
    # 顶栏不再堆三连次要按钮 / 独立导出手册弹窗
    assert "平台操作帮助" not in sources
    assert "导出对接手册" not in sources
    assert "用 Markdown 创建" not in sources
    assert "EventIntegrationGuideExportModal" not in sources
    assert "openGenericGuideExport" not in sources


def test_workbench_create_uses_config_templates():
    sources = _read(SOURCES)
    assert "手填基本信息" in sources
    assert "用配置模板" in sources
    assert "从配置模板开始" in sources
    assert "createMode" in sources
    assert "openCreate('markdown')" in sources
    assert "applyMdPreset" in sources
    assert "if (!preset) return" in sources
    assert "EVENT_SOURCE_MD_PRESETS" in sources
    assert "createMdUseAi = ref(false)" in sources
    assert "runCreateMdPreview" in sources
    assert "runCreateMdApply" in sources
    assert "create-template" in sources
    assert "粘贴 Markdown" not in sources


def test_detail_move_ip_policy_guards_undefined_row():
    detail = _read(DETAIL)
    assert "function moveIpPolicyRule" in detail
    assert "if (!row) return" in detail


def test_event_source_md_templates_contain_schema():
    src = _read(TEMPLATES)
    assert "nanzi.event_source/v1" in src
    assert "getDefaultEventSourceMdTemplate" in src
    assert "EVENT_SOURCE_MD_PRESETS" in src
    assert "simple-json" in src
    assert "order" in src
    assert "source_key:" in src
    assert "mapping:" in src
    assert "routes:" in src


def test_detail_wires_help_and_config_md_labels():
    detail = _read(DETAIL)
    assert "EventCenterOpsHelpDrawer" in detail
    assert "EventIntegrationGuideExportModal" not in detail
    assert "平台操作帮助" not in detail
    assert "导出本源对接文档" not in detail
    assert "查看对接说明" in detail
    assert "openOpsHelp" in detail
    assert "start-on-docs" in detail or "startOnDocs" in detail
    assert "导出配置 Markdown" in detail
    assert "导入配置 Markdown" in detail
    # 短「导出 MD / 导入 MD」不再作为顶栏文案
    assert "\n            导出 MD\n" not in detail
    assert "\n            导入 MD\n" not in detail


def test_readable_config_md_mentions_outcome_loop():
    body = _read(READABLE)
    assert "外部对接（查结局）" in body
    assert "不**主动回调" in body or "不主动回调" in body
    assert "给对方看的对接说明" in body
    assert "配置 Markdown" in body
    assert "IP 策略" in body
    assert "paused" in body
    assert "无 `claimed`" in body
