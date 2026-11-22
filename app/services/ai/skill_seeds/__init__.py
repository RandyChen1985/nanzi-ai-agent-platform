"""随仓库分发的平台技能种子（运行时同步到 SKILLS_DIR）。"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

_SEED_ROOT = Path(__file__).resolve().parent


def ensure_platform_skill_seeds(skills_dir: str | None = None) -> list[str]:
    """把仓库内 skill_seeds/* 同步到平台技能目录（已存在同名目录则跳过，不覆盖人工改动）。"""
    from app.core.config import settings

    target_root = Path(skills_dir or settings.SKILLS_DIR)
    target_root.mkdir(parents=True, exist_ok=True)
    installed: list[str] = []
    for seed_dir in sorted(_SEED_ROOT.iterdir()):
        if not seed_dir.is_dir() or seed_dir.name.startswith("_"):
            continue
        if not (seed_dir / "SKILL.md").is_file():
            continue
        dest = target_root / seed_dir.name
        if dest.exists():
            continue
        try:
            shutil.copytree(seed_dir, dest)
            installed.append(seed_dir.name)
            logger.info("Installed platform skill seed %s -> %s", seed_dir.name, dest)
        except Exception:
            logger.warning("Failed to install skill seed %s", seed_dir.name, exc_info=True)
    return installed
