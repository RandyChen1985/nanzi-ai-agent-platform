"""
手动调用 RAGFlow retrieval 接口（不进 CI）。

本地运行前设置环境变量（勿将密钥写入仓库或提交 git）：

  export RAGFLOW_API_KEY='ragflow-...'
  export MANUAL_RAGFLOW_RETRIEVAL_URL='https://yunshu-ragflow.yovole.net/api/v1/retrieval'  # 可选
  export MANUAL_RAGFLOW_DATASET_IDS='9300cf8c26ab11f198f852ead4b3b62c'  # 可选，逗号分隔多个

  python tests/manual_test_ragflow_search_custom.py
"""

import asyncio
import json
import logging
import os
import sys

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def _require_env(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        print(f"❌ 需设置环境变量 {name} 后再运行本脚本。", file=sys.stderr)
        sys.exit(1)
    return value


def _dataset_ids_from_env() -> list[str]:
    raw = (
        os.environ.get("MANUAL_RAGFLOW_DATASET_IDS", "9300cf8c26ab11f198f852ead4b3b62c").strip()
    )
    return [part.strip() for part in raw.split(",") if part.strip()]


async def test_ragflow_search():
    url = os.environ.get(
        "MANUAL_RAGFLOW_RETRIEVAL_URL",
        "https://yunshu-ragflow.yovole.net/api/v1/retrieval",
    ).strip()
    api_key = _require_env("RAGFLOW_API_KEY")

    payload = {
        "question": "查询标识为1.3.6.1.4.1.93450.1.2349.4_SH_JQ_01的点位实时数据和历史数据。",
        "dataset_ids": _dataset_ids_from_env(),
        "top_k": 2,
        "page_size": 10,
        "similarity_threshold": 0.4,
        "vector_similarity_weight": 0.85,
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    logger.info("发送检索请求到: %s", url)
    logger.info("Payload: %s", json.dumps(payload, ensure_ascii=False, indent=2))

    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        try:
            response = await client.post(url, headers=headers, json=payload)

            logger.info("HTTP 状态码: %s", response.status_code)

            if response.status_code == 200:
                res_json = response.json()
                logger.info("响应代码: %s", res_json.get("code"))

                if res_json.get("code") == 0:
                    data = res_json.get("data", [])
                    chunks = data if isinstance(data, list) else data.get("chunks", [])

                    logger.info("成功获取到 %s 个数据块", len(chunks))

                    for i, chunk in enumerate(chunks):
                        doc_name = (
                            chunk.get("document_keyword")
                            or chunk.get("doc_name")
                            or chunk.get("docnm_kwd")
                            or chunk.get("document_name")
                            or "未知文档"
                        )
                        similarity = chunk.get("similarity", 0.0)
                        content = chunk.get("content_with_weight") or chunk.get("content") or "无内容"

                        print(
                            f"\n--- Result {i+1} (Similarity: {similarity:.4f}, Doc: {doc_name}) ---"
                        )
                        print(
                            f"Content: {content[:200]}..."
                            if len(content) > 200
                            else f"Content: {content}"
                        )
                else:
                    logger.error("RAGFlow 业务错误: %s", res_json.get("message"))
            else:
                logger.error("HTTP 请求失败: %s", response.text)

        except Exception as e:
            logger.error("测试过程中发生异常: %s", str(e))


if __name__ == "__main__":
    asyncio.run(test_ragflow_search())