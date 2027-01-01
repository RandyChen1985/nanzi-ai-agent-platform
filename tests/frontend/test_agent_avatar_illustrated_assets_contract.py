"""智能体头像插画风资源契约（2027-01-01 原型确认后落地）。

固定口径：
1. 原有 18 个老图标逐字节不变，不能用新风格覆盖；
2. 82 个非老非默认图标全部换成插画风静态 SVG：三色渐变背景 + 白色渐变主体 +
   彩色细节/高光，32px 下仍可辨认；不得退回细线描边；
3. 插画定义与生成器纳入仓库，`--check` 能证明“源码定义 → 资源文件”一致；
4. 资源仍然是短路径独立 SVG（<4KB），不引入外部图片、字体或图标库。
"""

import hashlib
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "frontend/src/utils/agentAvatarLibrary.ts"
ASSET_DIR = ROOT / "frontend/public/agent-avatars"
GENERATOR = ROOT / "frontend/scripts/generate-agent-avatars.mjs"

RECORD_PATTERN = re.compile(
    r'\{ id: "([^"]+)", name: "([^"]+)", group: "([a-z]+)"(?:, isDefault: true)? \}'
)

LEGACY_IDS = (
    "default",
    "robot",
    "spark",
    "cyber",
    "scholar",
    "service",
    "analytics",
    "shield",
    "code",
    "creative",
    "writer",
    "translate",
    "legal",
    "finance",
    "medical",
    "devops",
    "marketing",
    "assistant",
)

# 老图标是已上线视觉，本轮只改 82 个新图标；用内容哈希锁定，改一个字节都会报错。
LEGACY_ASSET_SHA256 = {
    "default": "7628edb726606cbf3e35274f844ac15b44af9048aa324c68f8352a521c5909a9",
    "robot": "b0ec7dd73531abed4d9573b8cf7bbf987b7925aeefb2726d2043e67c95b152b8",
    "spark": "43fd20e17d9f6540e55b45a0096330016b9f8e4e581965a95d2e413e5645918a",
    "cyber": "bd551e08b0dff9780bd56b9f747abaf5b01a1bc2113121d2a7fe73716e9669b1",
    "scholar": "e5d5c600210005cff07ff720472dec8c398c41bbb4ab22fcf2bf281ee52a3ec4",
    "service": "28ca5d949b3d8dc8186c09b717064baccd944ae6d258e541dde5618d23c1dae2",
    "analytics": "246fe61fb230fb995261b3430c7d9c8030a16d9c9926caa63f8b7398d68a03c3",
    "shield": "21a45b852d184731cdd589de2e9a51e79be7e0dc878405e0d7ed17ae8d95e302",
    "code": "8cddc9a6024e584c8328b5c3a4f4d3741e59396c77871faa7a21824734f042c4",
    "creative": "08beab320bb61876242627361b37786bcd869aa4d0cd96b9375190c276ceea36",
    "writer": "3828ef3cef69d3da4ae7edbf83a1991b81c621ba7578c57a5c16488343a95b3d",
    "translate": "a7cbcc4b4785a314de8e7fbb8d350d95ebfe88a4993623e190ee175e44a070ba",
    "legal": "b890b97e63c5410da712b0d0b32bc2a4ae151aa8f3704b7d39fca38ee025c5fc",
    "finance": "50870f5025d5febc0d190018cf5c64fff1e032d483a858e6fd4a9647ef4ef2be",
    "medical": "bd6329ef8b7a95c32fd5c88f8c6f95c3205b25d269a5b66582388fac9b49b0da",
    "devops": "904fc5e999c6ffdf1f4c4bc25670a9d0b6aed97ee3f06fa17336db1189b637b3",
    "marketing": "7ec3389bbaffbe2aabddb56950da9889aeb251d418b96cff091983ff2f740678",
    "assistant": "777d97d7dff8404625970fdfd430f5151f34a53a4778019da699879e866bea95",
}


def _records() -> list[tuple[str, str, str]]:
    records = RECORD_PATTERN.findall(LIBRARY.read_text(encoding="utf-8"))
    assert len(records) == 100, f"解析到 {len(records)} 条预设记录，期望 100"
    return records


def _new_icon_ids() -> list[str]:
    ids = [preset_id for preset_id, _name, _group in _records() if preset_id not in LEGACY_IDS]
    assert len(ids) == 82, f"本轮应重绘 82 个新图标，实际 {len(ids)}"
    assert len(set(ids)) == 82, "新图标 id 不得重复"
    return ids


def _legacy_asset_path(preset_id: str) -> Path:
    if preset_id == "default":
        return ROOT / "frontend/src/assets/nanzi-agent-avatar.svg"
    return ASSET_DIR / f"nanzi-agent-avatar-{preset_id}.svg"


def test_legacy_18_assets_are_byte_identical():
    """老 18 个是已上线视觉，必须原样保留。"""
    assert len(LEGACY_IDS) == 18
    assert set(LEGACY_ASSET_SHA256) == set(LEGACY_IDS)

    for preset_id in LEGACY_IDS:
        path = _legacy_asset_path(preset_id)
        assert path.is_file(), path
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == LEGACY_ASSET_SHA256[preset_id], f"老图标被改动：{preset_id}"


def test_generator_reproduces_all_82_illustrated_assets():
    """定义、生成器与 82 个资源必须一一对应，避免以后只改其中一边。"""
    if shutil.which("node") is None:
        pytest.skip("需要 node 才能校验资源生成器")
    assert GENERATOR.is_file(), "必须提供可复现的插画资源生成器"
    assert (ROOT / "frontend/scripts/agent-avatar-illustrations.mjs").is_file()

    proc = subprocess.run(
        ["node", str(GENERATOR), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "82" in proc.stdout, proc.stdout


def test_82_new_assets_use_illustrated_solid_style():
    """新 82 个需要立体、粗主体、有插画细节，而不是原来的统一细线。"""
    new_ids = _new_icon_ids()
    digests: set[str] = set()

    for preset_id in new_ids:
        asset_path = ASSET_DIR / f"nanzi-agent-avatar-{preset_id}.svg"
        assert asset_path.is_file(), asset_path.name
        source = asset_path.read_text(encoding="utf-8")

        # 能被 XML 解析，且是 128 画布 + 插画风标记
        root = ET.fromstring(source)
        assert root.tag.endswith("svg"), preset_id
        assert root.attrib.get("viewBox") == "0 0 128 128", preset_id
        assert root.attrib.get("data-avatar-style") == "illustrated", preset_id

        # 三色背景渐变 + 白色主体渐变：立体感与统一性
        bg_gradient = re.search(
            rf'<linearGradient id="bg-{re.escape(preset_id)}"[^>]*>.*?</linearGradient>',
            source,
            re.S,
        )
        assert bg_gradient, f"{preset_id} 缺少三色背景渐变"
        assert len(re.findall(r"<stop\b", bg_gradient.group(0))) == 3, preset_id

        white_gradient = re.search(
            rf'<linearGradient id="w-{re.escape(preset_id)}"[^>]*>.*?</linearGradient>',
            source,
            re.S,
        )
        assert white_gradient, f"{preset_id} 缺少白色主体渐变"
        assert len(re.findall(r"<stop\b", white_gradient.group(0))) == 2, preset_id

        # 除已确认的「智能生成」用粗白描边画魔杖外，每个图标都要有白色渐变主体；
        # 细节色必须从 art 区域提取，不能把背景三色渐变本身算成「彩色细节」。
        white_ref = f'fill="url(#w-{preset_id})"'
        white_refs = source.count(white_ref)
        white_stroke = re.search(r'stroke="#ffffff" stroke-width="(?:[7-9]|[1-9][0-9]+)"', source)
        assert white_refs >= 1 or (preset_id == "magic" and white_stroke), (
            f"{preset_id} 白色主体不够突出"
        )
        art_source = source.split('<circle cx="64" cy="64" r="58"', 1)[1]
        art_colors = {value.lower() for value in re.findall(r"#[0-9a-fA-F]{6}", art_source)}
        detail_colors = {value for value in art_colors if value not in {"#ffffff", "#e2e8f0"}}
        assert detail_colors, f"{preset_id} 缺少 art 区域的彩色/高光细节"

        # 不得残留旧细线版的统一缩放和 1.8 线宽
        assert "{{W}}" not in source, preset_id
        assert "scale(2.6667)" not in source, f"{preset_id} 仍是旧细线缩放"
        assert 'stroke-width="1.8"' not in source, f"{preset_id} 仍使用细线线宽"

        # 文件内自包含：所有 id 引用都有定义，没有外部图片/data URI
        defined_ids = set(re.findall(r'id="([^"]+)"', source))
        referenced_ids = set(re.findall(r"url\(#([^)]+)\)", source))
        assert referenced_ids <= defined_ids, f"{preset_id} 有未定义的引用"
        assert "<image" not in source, preset_id
        assert "data:image" not in source, preset_id
        assert 'href="http' not in source and "href='http" not in source, preset_id

        # public 静态资源小于 Vite 4KB 内联阈值，短路径保持稳定
        assert asset_path.stat().st_size < 4096, preset_id
        digests.add(hashlib.sha256(asset_path.read_bytes()).hexdigest())

    assert len(digests) == 82, "82 个新图标不得互相复制成同一张"
