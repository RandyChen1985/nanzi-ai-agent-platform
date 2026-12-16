"""集成契约：平台 RuntimeTool 的超长结果应由 AgentScope 卸载，而不是在平台侧丢弃。"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel


pytestmark = pytest.mark.no_infrastructure


def _tool_result_text(block: Any) -> str:
    output = getattr(block, "output", "")
    if isinstance(output, str):
        return output
    return "".join(getattr(item, "text", "") for item in (output or []))


@pytest.mark.asyncio
async def test_agentscope_offloads_oversized_runtime_tool_result(monkeypatch):
    from agentscope.agent import Agent, ContextConfig, ReActConfig
    from agentscope.credential import CredentialBase
    from agentscope.message import TextBlock, ToolCallBlock, UserMsg
    from agentscope.model import ChatModelBase, ChatResponse

    from app.services import config_service as config_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec, build_toolkit

    async def _get(key: str, default: str | None = None) -> str | None:
        return "1000000" if key == "tool_result_hard_max_chars" else default

    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type("FakeConfigService", (), {"get": staticmethod(_get)}),
    )

    class FakeCredential(CredentialBase):
        @classmethod
        def get_chat_model_class(cls):
            return FakeModel

    class FakeModel(ChatModelBase):
        class Parameters(BaseModel):
            pass

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.formatter = type(
                "FakeFormatter",
                (),
                {"supported_input_media_types": ["image", "text"]},
            )()
            self.tool_result_texts: list[str] = []

        async def _call_api(self, model_name, messages, tools=None, tool_choice=None, **kwargs):
            result_blocks = [
                block
                for message in messages
                for block in message.get_content_blocks("tool_result")
            ]
            if not result_blocks:
                return ChatResponse(
                    content=[
                        ToolCallBlock(
                            id="call_big_1",
                            name="big_lookup",
                            input="{}",
                        )
                    ],
                    is_last=True,
                )
            self.tool_result_texts.append(_tool_result_text(result_blocks[0]))
            return ChatResponse(content=[TextBlock(text="done")], is_last=True)

    class FakeOffloader:
        def __init__(self) -> None:
            self.offloaded: list[Any] = []

        async def offload_tool_result(self, session_id, tool_result):
            self.offloaded.append(tool_result)
            return "workspace/tool-result.txt"

        async def offload_context(self, session_id, messages):
            return "workspace/context.txt"

        async def offload_data_block(self, block):
            return block

    payload = "x" * 70_000 + "TAIL_SENTINEL"

    async def big_lookup() -> str:
        return payload

    toolkit = build_toolkit(
        [
            RuntimeToolSpec(
                name="big_lookup",
                description="Big lookup",
                parameters_schema={"type": "object", "properties": {}},
                source_type="static",
                callable=big_lookup,
                permission_scope="read",
            )
        ]
    )
    model = FakeModel(
        credential=FakeCredential(),
        model="fake-offload",
        parameters=FakeModel.Parameters(),
        stream=False,
        max_retries=0,
    )
    offloader = FakeOffloader()
    agent = Agent(
        name="general",
        system_prompt="You are a general assistant.",
        model=model,
        toolkit=toolkit,
        offloader=offloader,
        context_config=ContextConfig(tool_result_limit=1000),
        react_config=ReActConfig(max_iters=3),
    )

    async for _event in agent.reply_stream(UserMsg("user", "lookup")):
        pass

    assert offloader.offloaded, "超过 token 阈值后应调用 offloader"
    assert "TAIL_SENTINEL" in _tool_result_text(offloader.offloaded[0])
    assert model.tool_result_texts
    assert "<<<TRUNCATED>>>" in model.tool_result_texts[0]
    assert "workspace/tool-result.txt" in model.tool_result_texts[0]
