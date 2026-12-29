import json
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _run_typescript(expression: str):
    module_path = "frontend/src/utils/clientRequestId.ts"
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync({json.dumps(module_path)}, 'utf8');
const code = ts.transpileModule(source, {{
  compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
}}).outputText;
const moduleRef = {{ exports: {{}} }};
new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, id => require(id));
const api = moduleRef.exports;
const result = await (async () => {{ {expression} }})();
process.stdout.write(JSON.stringify(result));
}})().catch(error => {{ console.error(error); process.exit(1); }});
"""
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def test_request_id_generator_returns_distinct_ids():
    result = _run_typescript(
        """
const first = api.createClientRequestId();
const second = api.createClientRequestId();
return { first, second, distinct: first !== second, bounded: first.length <= 128 && second.length <= 128 };
""",
    )
    assert result["distinct"] is True
    assert result["bounded"] is True


def test_pages_send_the_same_snapshot_id_to_the_completion_endpoint():
    # EmbedChat 已将 ChatSendSnapshot 抽至 types/embedChat.ts、发送流抽至 useEmbedSendMessage.ts
    embed_view = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed_view
    embed_types = (ROOT / "frontend/src/types/embedChat.ts").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "export interface ChatSendSnapshot" in embed_types
    assert "clientRequestId: string" in embed_types[embed_types.index("export interface ChatSendSnapshot"):]
    embed_sender_start = embed_send.index("const sendMessageInternal")
    assert "createClientRequestId()" in embed_send[:embed_sender_start]
    assert "client_request_id = snapshot.clientRequestId" in embed_send[embed_sender_start:]

    debug_source = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")
    snapshot_start = debug_source.index("interface ChatSendSnapshot")
    sender_start = debug_source.index("const sendMessageInternal", snapshot_start)
    sender = debug_source[sender_start:]
    assert "clientRequestId: string" in debug_source[snapshot_start:sender_start]
    assert "client_request_id = snapshot.clientRequestId" in sender
    assert "createClientRequestId()" in debug_source[snapshot_start:sender_start]

