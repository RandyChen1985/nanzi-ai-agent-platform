"""
手动列举 RAGFlow datasets（GET /api/v1/datasets，不进 CI）。

本地运行前设置环境变量（勿将密钥写入仓库或提交 git）：

  export RAGFLOW_API_KEY='ragflow-...'
  export MANUAL_RAGFLOW_URL='http://175.102.130.108'  # 可选

  python tests/manual_test_list_ragflow_datasets.py
"""

import asyncio
import os
import sys

import httpx


def _require_env(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        print(f"❌ 需设置环境变量 {name} 后再运行本脚本。", file=sys.stderr)
        sys.exit(1)
    return value


async def test_list_ragflow_datasets(url, api_key):
    """
    Test script to verify listing RAGFlow datasets via GET /api/v1/datasets.
    """
    base_url = url.rstrip("/")
    list_url = f"{base_url}/api/v1/datasets"

    print("🔍 Testing List RAGFlow Datasets")
    print(f"📡 URL: {list_url}")

    headers = {
        "Authorization": f"Bearer {api_key}",
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.get(list_url, headers=headers)
            print(f"   -> Status Code: {resp.status_code}")

            if resp.status_code == 200:
                data = resp.json()
                print(f"   ✅ SUCCESS! Found {len(data.get('data', []))} datasets.")
                if data.get("data"):
                    for ds in data["data"]:
                        print(f"      - ID: {ds.get('id')}, Name: {ds.get('name')}")
                else:
                    print("      (Empty list)")
            else:
                print(f"   ❌ Failed: {resp.status_code}")
                print(f"   Response: {resp.text}")

        except Exception as e:
            print(f"   ❌ Exception: {str(e)}")


if __name__ == "__main__":
    ragflow_url = os.environ.get("MANUAL_RAGFLOW_URL", "http://175.102.130.108").strip()
    ragflow_key = _require_env("RAGFLOW_API_KEY")

    asyncio.run(test_list_ragflow_datasets(ragflow_url, ragflow_key))