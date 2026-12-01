"""
手动连通 OpenClaw 生产/预发 API（不进 CI）。

本地运行前设置环境变量（勿将密钥写入仓库或提交 git）：

  export MANUAL_OPENCLAW_API_KEY='<你的 OpenClaw API Key>'
  export MANUAL_OPENCLAW_BASE_URL='https://yunshu-openclaw.yovole.net/'  # 可选
  export MANUAL_OPENCLAW_MODEL_ID='openclaw:nanzi_bot'                   # 可选

  python tests/manual_test_openclaw_real.py
"""

import asyncio
import os
import sys

from app.services.ai.openclaw_client import OpenClawClient


def _require_env(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        print(f"❌ 需设置环境变量 {name} 后再运行本脚本。", file=sys.stderr)
        sys.exit(1)
    return value


async def test_real_openclaw_call():
    """
    真正的网络请求测试：直接请求 OpenClaw API。
    """
    print("🚀 [1/3] 初始化 OpenClawClient (真实生产环境)...")
    client = OpenClawClient()

    base_url = (
        os.environ.get("MANUAL_OPENCLAW_BASE_URL", "https://yunshu-openclaw.yovole.net/").strip()
    )
    api_key = _require_env("MANUAL_OPENCLAW_API_KEY")
    model_id = os.environ.get("MANUAL_OPENCLAW_MODEL_ID", "openclaw:nanzi_bot").strip()

    print(f"📡 目标地址: {base_url}")
    print(f"🤖 机器人 ID: {model_id}")

    query = (
        "你好，请自我介绍并确认你现在是否收到了来自 'chenxiaolong' 的请求。"
        "如果收到了，请用中文简洁回复。"
    )
    history = []

    config = {
        "model": model_id,
        "base_url": base_url,
        "api_key": api_key,
        "stream": False,
    }

    print("\n🚀 [2/3] 发送真实非流式请求 (User: chenxiaolong, Stream: False)...")
    print("-" * 50)

    full_answer = ""
    try:
        async for chunk in client.chat_stream(
            query=query,
            history=history,
            config=config,
            conversation_id="test-real-prod-flow",
            user="chenxiaolong",
        ):
            if chunk.get("type") == "answer":
                content = chunk.get("content", "")
                full_answer += content
                print(content, end="", flush=True)
            elif chunk.get("type") == "error":
                print(f"\n❌ API 报错: {chunk.get('content')}")

        print("\n" + "-" * 50)
        print("🚀 [3/3] 真实请求测试结束。")
        if full_answer:
            print("✅ [SUCCESS] 已成功收到 OpenClaw 真实返回！")
        else:
            print("⚠️ [WARNING] 请求已完成但没有收到内容。请检查 OpenClaw 服务状态。")

    except Exception as e:
        print(f"\n❌ 网络请求异常: {str(e)}")


if __name__ == "__main__":
    asyncio.run(test_real_openclaw_call())