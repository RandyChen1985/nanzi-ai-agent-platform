"""前后端文本编码判定的**跨语言对拍**。

为什么需要它：预览用前端（浏览器 `TextDecoder`）判码，写回用后端（Python codec）判码。
两边只要在一类字节上分歧，就会出现「画布显示正常、保存后编码却变了」这种极难排查的问题
（用户看到的是文件被悄悄改写）。所以拿同一批字节分别跑两端，逐条比对判定结论。

已知并接受的差异（不是 bug，两端都符合各自标准）：

- 孤立的 ``0x80`` 字节：WHATWG 的 gb18030 解码器解作 ``U+20AC``，Python 的 ``gb18030``
  codec 判为非法 → 前端判 ``gb18030`` / 后端判 ``lossy``。后端更保守（拒绝写回）。
  真实 GBK 文本里 ``0x80`` 只作为双字节的第二字节出现，那里两端规则一致，因此单列出来
  显式断言，而不是悄悄跳过。
"""

import base64
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.utils.text_encoding import decode_text_bytes

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TEXT_ENCODING_TS = ROOT / "frontend/src/utils/textEncoding.ts"


def _cases() -> list[dict]:
    """一批能覆盖各判定分支的字节样本（名称 → 原始字节 + 是否按「截断前缀」解码）。"""
    raw_cases: list[tuple[str, bytes, bool]] = [
        ("gbk_chinese", "姓名,部门,备注\n张三,研发部\n".encode("gbk"), False),
        ("utf8_chinese", "姓名,部门,备注\n张三,研发部\n".encode("utf-8"), False),
        ("utf8_bom", b"\xef\xbb\xbf" + "姓名,部门\n".encode("utf-8"), False),
        ("utf16le_bom", "姓名,部门\n".encode("utf-16"), False),
        ("utf16be_bom", b"\xfe\xff" + "姓名,部门\n".encode("utf-16-be"), False),
        ("utf16le_nobom_ascii", "name,dept\nzhang,rd\n".encode("utf-16-le"), False),
        # 无 BOM 的纯中文 UTF-16 没有 NUL 特征，两端都会退成 gb18030（业界通病），要求的
        # 只是「两端一致」，不是「判对」
        ("utf16le_nobom_chinese", "姓名,部门\n".encode("utf-16-le"), False),
        ("ascii_only", b"name,dept\nzhang,rd\n", False),
        ("jpeg_header", bytes([0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, 0x4A, 0x46, 0x49, 0x46]), False),
        ("control_heavy", b"\x01\x02\x03" * 40, False),
        ("empty", b"", False),
        ("gbk_long", ("姓名,部门\n张三,研发部\n" * 40000).encode("gbk"), False),
        # 切在多字节序列中间（尾部残字节）：前端没有「这是前缀」的上下文，两端都当完整
        # 文件处理，要求结论一致。`truncated=True` 的截断读取语义只在后端单测里覆盖。
        ("utf8_cut_multibyte", b"id,name\n1," + "研发".encode("utf-8")[:-1] + b"\n", False),
        ("gbk_cut_multibyte", b"id,name\n1," + "研发".encode("gbk")[:-1] + b"\n", False),
        ("latin1_bytes", bytes([0xE9, 0x74, 0xE9, 0x2C]), False),
        ("mixed_gbk_ascii", b"id,name\n1," + "张三".encode("gbk") + b"\n", False),
        # 孤立 0x80（CP936 的 €）：两端**编码结论不同**（WHATWG vs Python），但 lossy
        # 必须一致——否则会出现「界面正常、保存永远 409」的永久阻塞
        ("lone_0x80", b"\xbd\xf0\xb6\xee\n100\x80,1\n", False),
        # 0x80 作为双字节序列的第二字节：合法 GBK，两端都应正常（不误伤）
        ("0x80_as_second_byte", b"\x81\x80\n", False),
        # BOM 与正文编码不符：两端都必须判 lossy（S1 回归，靠这条守住跨语言一致）
        ("utf8_bom_gbk_body", b"\xef\xbb\xbf" + ("姓名,部门,备注\n" * 10).encode("gbk"), False),
    ]
    return [
        {
            "name": name,
            "b64": base64.b64encode(payload).decode("ascii"),
            "truncated": truncated,
        }
        for name, payload, truncated in raw_cases
    ]


def _backend_verdicts(cases: list[dict]) -> dict[str, tuple[str, bool]]:
    verdicts = {}
    for case in cases:
        raw = base64.b64decode(case["b64"])
        _text, encoding, lossy = decode_text_bytes(raw, truncated=case["truncated"])
        verdicts[case["name"]] = (encoding.name, lossy)
    return verdicts


def _frontend_verdicts(cases: list[dict], tmp_path: Path) -> dict[str, tuple[str, bool]]:
    script = tmp_path / "parity.mjs"
    script.write_text(
        "import fs from 'node:fs'\n"
        f"import {{ decodeTextBytes }} from {json.dumps(TEXT_ENCODING_TS.as_posix())!s}\n"
        "const cases = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))\n"
        "const out = {}\n"
        "for (const c of cases) {\n"
        "  const bytes = new Uint8Array(Buffer.from(c.b64, 'base64'))\n"
        "  const decoded = decodeTextBytes(\n"
        "    bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength),\n"
        "  )\n"
        "  out[c.name] = [decoded.encoding, decoded.lossy]\n"
        "}\n"
        "process.stdout.write(JSON.stringify(out))\n",
        encoding="utf-8",
    )
    cases_file = tmp_path / "cases.json"
    cases_file.write_text(json.dumps(cases), encoding="utf-8")

    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(script), str(cases_file)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return {name: (value[0], bool(value[1])) for name, value in json.loads(proc.stdout).items()}


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能跑前端解码器")
def test_frontend_and_backend_agree_on_every_sample(tmp_path):
    cases = _cases()
    backend = _backend_verdicts(cases)
    frontend = _frontend_verdicts(cases, tmp_path)

    # 安全相关的结论是 lossy：两端必须完全一致，否则会出现「界面正常但保存永远失败」
    # （前端可存 / 后端拒写）或「前端禁存 / 后端其实能写」的不一致体验。
    lossy_mismatches = {
        name: (backend[name][1], frontend[name][1])
        for name in backend
        if backend[name][1] != frontend[name][1]
    }
    assert not lossy_mismatches, (
        f"前后端 lossy 判定必须一致（实际分歧：{lossy_mismatches}）"
    )

    # 编码名允许在已知白名单内不同（WHATWG 与 Python 的 gb18030 对孤立 0x80 的处理不同）
    encoding_mismatches = {
        name: (backend[name][0], frontend[name][0])
        for name in backend
        if backend[name][0] != frontend[name][0]
    }
    assert set(encoding_mismatches) <= {"lone_0x80"}, (
        f"出现了未记录的编码判定分歧：{encoding_mismatches}"
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能跑前端解码器")
def test_known_divergence_on_lone_0x80_is_bounded(tmp_path):
    """孤立的 0x80 是标准差异：前端能解、后端判非法（更保守，拒绝写回）。"""
    case = [{"name": "single_0x80", "b64": base64.b64encode(bytes([0x80])).decode("ascii"), "truncated": False}]

    backend = _backend_verdicts(case)
    frontend = _frontend_verdicts(case, tmp_path)

    assert frontend["single_0x80"] == ("gb18030", True), (
        "WHATWG 把 0x80 解作 €；但前端必须标 lossy —— 后端解不了，保存必然失败"
    )
    assert backend["single_0x80"] == ("utf-8", True), "Python 判非法 → lossy（禁止写回）"
