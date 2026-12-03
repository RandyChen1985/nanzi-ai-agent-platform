"""随仓库分发的平台技能种子（运行时同步到 SKILLS_DIR）。"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

_SEED_ROOT = Path(__file__).resolve().parent


# 平台权威内容：已安装技能也要从种子刷新，避免半装后永远停在旧脚本/规则。
_REFRESH_SEED_DIRS = frozenset({"scripts", "references"})


def _repair_missing_seed_paths(seed_dir: Path, dest: Path) -> list[str]:
    """目录已存在时：只补种子里有、目标缺失的顶层路径（如 scripts/），不覆盖已有文件。"""
    repaired: list[str] = []
    for child in seed_dir.iterdir():
        if child.name.startswith(".") or child.name.startswith("_"):
            continue
        target = dest / child.name
        if target.exists():
            continue
        try:
            if child.is_dir():
                shutil.copytree(child, target)
            else:
                shutil.copy2(child, target)
            repaired.append(child.name)
        except Exception:
            logger.warning(
                "Failed to repair skill seed path %s -> %s",
                child,
                target,
                exc_info=True,
            )
    return repaired


def _refresh_seed_owned_dirs(seed_dir: Path, dest: Path) -> list[str]:
    """覆盖同步 scripts/、references/（机器权威），其余顶层仍不覆盖人工改动。"""
    refreshed: list[str] = []
    for name in sorted(_REFRESH_SEED_DIRS):
        source = seed_dir / name
        if not source.exists():
            continue
        target = dest / name
        try:
            if target.exists():
                shutil.rmtree(target) if target.is_dir() else target.unlink()
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                shutil.copy2(source, target)
            refreshed.append(name)
        except Exception:
            logger.warning(
                "Failed to refresh skill seed path %s -> %s",
                source,
                target,
                exc_info=True,
            )
    return refreshed


def ensure_platform_skill_seeds(skills_dir: str | None = None) -> list[str]:
    """把仓库内 skill_seeds/* 同步到平台技能目录。

    - 目标不存在：整树复制。
    - 目标已存在：补缺失顶层路径，并强制刷新 scripts/、references/。
    """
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
        try:
            if not dest.exists():
                shutil.copytree(seed_dir, dest)
                installed.append(seed_dir.name)
                logger.info("Installed platform skill seed %s -> %s", seed_dir.name, dest)
                continue
            repaired = _repair_missing_seed_paths(seed_dir, dest)
            refreshed = _refresh_seed_owned_dirs(seed_dir, dest)
            if repaired or refreshed:
                installed.append(seed_dir.name)
                logger.info(
                    "Updated platform skill seed %s repaired=%s refreshed=%s -> %s",
                    seed_dir.name,
                    repaired,
                    refreshed,
                    dest,
                )
        except Exception:
            logger.warning("Failed to install skill seed %s", seed_dir.name, exc_info=True)
    return installed
