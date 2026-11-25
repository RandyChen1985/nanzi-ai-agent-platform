#!/usr/bin/env python3
"""本机开发：为指定 App 配齐开放安全（跑智能体三包 + IP + 轮换 Secret）。

用法（仓库根）：
  .venv/bin/python scripts/dev_configure_app_open_security.py expense platform-lab

凭据默认读 ADMIN_CREDENTIALS.md 中的本地账号；可用环境变量覆盖：
  LAB_ADMIN_USER / LAB_ADMIN_PASSWORD / LAB_PLATFORM_URL
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Iterable, List

import httpx

ROOT = Path(__file__).resolve().parents[1]
CREDS = ROOT / "ADMIN_CREDENTIALS.md"
BASE = (os.getenv("LAB_PLATFORM_URL") or "http://127.0.0.1:8002").rstrip("/")
RUN_AGENT_PACKS = ["app.catalog.read", "app.gate", "app.invoke", "app.external_ticket"]
LOCAL_IPS = ["127.0.0.1", "::1"]


def _load_admin() -> tuple[str, str]:
    user = (os.getenv("LAB_ADMIN_USER") or "").strip()
    password = (os.getenv("LAB_ADMIN_PASSWORD") or "").strip()
    if user and password:
        return user, password
    text = CREDS.read_text(encoding="utf-8") if CREDS.is_file() else ""
    m_user = re.search(r"用户名[：:`*\s]*`?([A-Za-z0-9._-]+)`?", text)
    m_pass = re.search(r"密码[：:`*\s]*`([^`]+)`", text)
    if not m_user or not m_pass:
        raise SystemExit("缺少管理员账号：写 ADMIN_CREDENTIALS.md 或设 LAB_ADMIN_USER/PASSWORD")
    return m_user.group(1), m_pass.group(1)


def _login(client: httpx.Client, username: str, password: str) -> None:
    r = client.post(
        f"{BASE}/api/portal/auth/login",
        json={"username": username, "password": password},
        timeout=30.0,
    )
    if r.status_code >= 400:
        raise SystemExit(f"登录失败 HTTP {r.status_code}: {r.text[:300]}")


def _configure(client: httpx.Client, app_id: str) -> dict:
    put = client.put(
        f"{BASE}/api/portal/app-center/admin/apps/{app_id}/open-security",
        json={"capability_packs": RUN_AGENT_PACKS, "ip_allowlist": LOCAL_IPS},
        timeout=30.0,
    )
    if put.status_code >= 400:
        raise SystemExit(f"[{app_id}] PUT open-security HTTP {put.status_code}: {put.text[:400]}")
    rot = client.post(
        f"{BASE}/api/portal/app-center/admin/apps/{app_id}/open-security/secret/rotate",
        timeout=30.0,
    )
    if rot.status_code >= 400:
        raise SystemExit(f"[{app_id}] rotate HTTP {rot.status_code}: {rot.text[:400]}")
    body = rot.json()
    data = body.get("data") if isinstance(body, dict) else body
    if not isinstance(data, dict):
        data = body if isinstance(body, dict) else {}
    secret = str(data.get("app_secret") or "")
    get = client.get(
        f"{BASE}/api/portal/app-center/admin/apps/{app_id}/open-security",
        timeout=30.0,
    )
    status = get.json()
    status_data = status.get("data") if isinstance(status, dict) and "data" in status else status
    return {
        "app_id": app_id,
        "app_secret": secret,
        "status": status_data,
    }


def main(argv: Iterable[str]) -> int:
    apps: List[str] = [a.strip() for a in argv if a.strip()] or ["expense", "platform-lab"]
    username, password = _load_admin()
    out = []
    with httpx.Client(follow_redirects=True) as client:
        _login(client, username, password)
        for app_id in apps:
            row = _configure(client, app_id)
            out.append(row)
            print(
                f"[ok] {app_id} packs={row['status'].get('capability_packs') if isinstance(row['status'], dict) else '?'} "
                f"secret_prefix={(row['app_secret'] or '')[:8]}…"
            )
    # 明文只打印一次，方便 Lab 机器身份粘贴；不要提交输出。
    print(json.dumps({r["app_id"]: r["app_secret"] for r in out}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
