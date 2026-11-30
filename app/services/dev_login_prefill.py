"""本地开发登录预填。

仅当仓库根目录存在 gitignored 的 `.local/credentials.json` 时生效。
生产环境没有该文件 → 公开配置不带预填 → 登录框保持空白。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CREDENTIALS_PATH = _REPO_ROOT / ".local" / "credentials.json"


def credentials_path() -> Path:
    return _CREDENTIALS_PATH


def load_dev_login_prefill() -> Optional[dict[str, str]]:
    """读取本机管理员凭据，供登录页预填。

    返回 ``{"username", "password"}``；文件不存在、损坏或缺字段时返回 None。
    故意不返回 api_key，避免登录页公开配置顺带泄露开发 Key。
    """
    path = credentials_path()
    if not path.is_file():
        return None
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 本地文件损坏时静默降级，不影响登录页
        logger.warning("读取本地开发登录凭据失败：%s", path, exc_info=True)
        return None
    if not isinstance(raw, dict):
        return None
    username = str(raw.get("username") or "").strip()
    password = raw.get("password")
    if not username or not isinstance(password, str) or password == "":
        return None
    return {"username": username, "password": password}
