"""
手动验证 RAGFlow POST /api/v1/retrieval（不进 CI）。

本地运行前设置环境变量（勿将密钥写入仓库或提交 git）：

  export RAGFLOW_API_KEY='ragflow-...'
  export MANUAL_RAGFLOW_URL='http://175.102.130.108'  # 可选
  export MANUAL_RAGFLOW_DATASET_IDS='32fb6f6eeb7a11f0a4530242ac120006'  # 可选，逗号分隔

  python tests/manual_test_ragflow_retrieval.py
"""

import asyncio
import json
import os
import sys

import httpx


def _require_env(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        print(f"❌ 需设置环境变量 {name} 后再运行本脚本。", file=sys.stderr)
        sys.exit(1)
    return value


def _dataset_ids_from_env() -> list[str]:
    raw = (
        os.environ.get("MANUAL_RAGFLOW_DATASET_IDS", "32fb6f6eeb7a11f0a4530242ac120006").strip()
    )
    return [part.strip() for part in raw.split(",") if part.strip()]


async def test_ragflow_retrieval(url, api_key, dataset_ids, query):
    """
    Test script to verify retrieving chunks from RAGFlow via POST /api/v1/retrieval.
    """
    base_url = url.rstrip("/")
    retrieval_url = f"{base_url}/api/v1/retrieval"

    print("🔍 Testing RAGFlow Retrieval")
    print(f"📡 URL: {retrieval_url}")
    print(f"📚 Dataset IDs: {dataset_ids}")
    print(f"❓ Query: {query}")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "question": query,
        "dataset_ids": dataset_ids,
        "page": 1,
        "page_size": 10,
        "similarity_threshold": 0.1,
        "vector_similarity_weight": 0.3,
        "top_k": 1024,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(retrieval_url, headers=headers, json=payload)
            print(f"   -> Status Code: {resp.status_code}")

            if resp.status_code == 200:
                data = resp.json()
                print(f"   -> Response Raw: {json.dumps(data, ensure_ascii=False, indent=2)}")

                if data.get("code") == 0:
                    chunks = (
                        data.get("data", {}).get("chunks", [])
                        if isinstance(data.get("data"), dict)
                        else data.get("data", [])
                    )
                    print(f"   ✅ SUCCESS! Found {len(chunks)} chunks.")
                else:
                    print(f"   ⚠️ API returned error code: {data.get('code')}")
            else:
                print(f"   ❌ Failed: {resp.status_code}")
                print(f"   Response: {resp.text}")

        except Exception as e:
            print(f"   ❌ Exception: {str(e)}")


if __name__ == "__main__":
    ragflow_url = os.environ.get("MANUAL_RAGFLOW_URL", "http://175.102.130.108").strip()
    ragflow_key = _require_env("RAGFLOW_API_KEY")
    dataset_ids = _dataset_ids_from_env()
    query = os.environ.get("MANUAL_RAGFLOW_QUERY", "机房列表").strip()

    asyncio.run(test_ragflow_retrieval(ragflow_url, ragflow_key, dataset_ids, query))