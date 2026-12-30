from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_message_renderer_marks_only_supported_script_languages_as_runnable():
    source = _source("frontend/src/components/MessageRenderer.vue")

    assert "RUNNABLE_CODE_LANGUAGES" in source
    assert "python3" in source
    assert "shell" in source
    assert "runnable: RUNNABLE_CODE_LANGUAGES.has(lang)" in source
    assert "langName: lang" in source


def test_chat_canvas_has_confirmed_inline_execution_with_live_output_and_stop():
    source = _source("frontend/src/components/embed/ChatCanvas.vue")
    composable = _source("frontend/src/composables/chat/useCodeExecution.ts")

    assert "useCodeExecution" in source
    assert "确认运行" in source
    assert "取消" in source
    assert "停止运行" in source
    assert "stdout" in source
    assert "stderr" in source
    assert "data.runnable" in source
    assert "/api/v1/chat/code-executions/stream" in composable
    assert "/api/v1/chat/code-executions/" in composable
    assert "conversation_id" in composable
    # 执行后端（local/docker/k8s）要能透出到画布：否则用户看到宿主路径无法判断
    # 脚本到底跑在哪里（这次「沙箱模式下仍取宿主路径」的现场就是这样被误读的）。
    assert "execution_backend" in composable
    assert "executionBackend" in composable
    assert "Docker 沙箱" in source


def test_code_execution_composable_parses_sse_and_exposes_running_state():
    source = _source("frontend/src/composables/chat/useCodeExecution.ts")

    for token in (
        "getReader()",
        "event:",
        "data:",
        "executionId",
        "isRunning",
        "outputChunks",
        "stopExecution",
    ):
        assert token in source


def test_workspace_source_files_keep_script_execution_metadata():
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")
    preview = _source("frontend/src/utils/workspaceFilePreview.ts")
    canvas_types = _source("frontend/src/types/canvas.ts")

    assert "props.data.runnable === true" in canvas
    assert "resolveWorkspaceScriptLanguage" in preview
    assert "runnable: !!scriptLanguage" in preview
    # sourcePath 已收敛到类型唯一来源
    assert "sourcePath?: string" in canvas_types
    assert "CanvasPanelData" in canvas


def test_code_execution_uses_code_and_output_tabs_instead_of_vertical_split():
    source = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "codeExecutionTab" in source
    assert "代码" in source
    assert "运行输出" in source
    assert "@click=\"codeExecutionTab = 'code'\"" in source
    assert "@click=\"codeExecutionTab = 'output'\"" in source
    assert "codeExecutionTab === 'output'" in source


def test_run_output_exposes_copy_and_ai_analysis_floaters():
    source = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "outputCopied" in source
    assert "copyCodeOutput" in source
    assert "发送到 AI 分析" in source
    assert "analyze-output" in source
    assert "codeOutputText" in source
    assert "hasCodeOutput" in source


def test_output_analysis_is_sent_after_prefilling_existing_chat_input():
    embed = _source("frontend/src/views/EmbedChat.vue")
    embed_citations = _source("frontend/src/composables/embed/useEmbedCitationsAndPreview.ts")
    debug = _source("frontend/src/views/AgentDebug.vue")

    assert "useEmbedCitationsAndPreview(" in embed
    for view_source, handler_source in ((embed, embed_citations), (debug, debug)):
        assert "@analyze-output=\"handleAnalyzeCodeOutput\"" in view_source
        assert "handleAnalyzeCodeOutput" in view_source
        handler = re.search(
            r"const handleAnalyzeCodeOutput = async \(question: string\) => \{([\s\S]*?)\n  ?\};",
            handler_source,
        )
        assert handler, "missing code-output analysis handler"
        # 发送方式改为把问题作为 content 直接交给 sendMessage（不再预填输入框后触发）。
        body = handler.group(1)
        assert "canvasVisible.value = false;" in body
        assert "sendMessage({ content: question });" in body


def test_workspace_canvas_preserves_script_metadata_when_normalizing_payload():
    source = _source("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    canvas_types = _source("frontend/src/types/canvas.ts")

    # langName / runnable 已随 WorkspaceCanvasPayload 收敛到画布类型唯一来源
    assert "langName?: string" in canvas_types
    assert "runnable?: boolean" in canvas_types
    assert "from '@/types/canvas'" in source or 'from "@/types/canvas"' in source
    assert "langName: payload.langName" in source
    assert "runnable: payload.runnable" in source
