"""工作区文本编码的**防回退**契约（纯静态断言，不需要数据库/浏览器）。

用户反馈的真实故障：GBK 的 CSV 上传后画布预览中文乱码，点编辑保存还把乱码写回原文件，
原文永久丢失。行为测试在别处（`tests/frontend/text_encoding.mjs` 跑前端探测、
`tests/api/v1/test_fs_text_encoding.py` 跑接口），本文件只钉住「实现不许退回老写法」：

预览链路上任何一处重新用 ``responseType: 'text'`` / ``response.text()``，浏览器就会按
UTF-8 硬解，GBK 中文立刻变 U+FFFD（不可逆）。这类回退不会让任何既有测试变红，但会把
已经修好的 bug 悄悄带回来，所以单独加锁。
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", script],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def _code_only(source: str) -> str:
    """去掉注释行，避免「解释为什么不能用 responseType: 'text'」的注释被当成实现。

    注释里几乎必然出现这两个字符串，不排除就会让断言永远通过（等于没测）。
    """
    kept = []
    for line in source.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("//", "*", "/*", "#")):
            continue
        kept.append(line)
    return "\n".join(kept)


# --------------------------------------------------------------------------- #
# 预览链路：必须取字节自行探测编码
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "relative_path",
    [
        "frontend/src/components/embed/ChatCanvas.vue",
        "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        "frontend/src/utils/workspaceFilePreview.ts",
        "frontend/src/utils/generatedFilePreview.ts",
        "frontend/src/components/chat/LogFilePreviewModal.vue",
    ],
)
def test_text_preview_never_delegates_utf8_decoding_to_browser(relative_path: str):
    """五个文本预览入口都不许让浏览器按 UTF-8 硬解。"""
    code = _code_only(_source(relative_path))

    assert "responseType: 'text'" not in code, relative_path
    assert 'responseType: "text"' not in code, relative_path
    # Response.text() 按规范固定 UTF-8 解码；CSV 分支以前就栽在这
    assert "response.text()" not in code, relative_path


def test_csv_loader_uses_arraybuffer_and_shared_decoder():
    """CSV 走 blob URL：必须 arrayBuffer + 共享解码器，而不是 `response.text()`。"""
    code = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "decodeTextBytes(await response.arrayBuffer())" in code
    assert "from '@/utils/textEncoding'" in code


def test_canvas_propagates_detected_encoding_into_panel_data():
    """探测到的编码要一路带到画布数据，保存时才知道该按什么编码写回。"""
    for relative_path in (
        "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        "frontend/src/utils/workspaceFilePreview.ts",
    ):
        code = _source(relative_path)
        assert "textEncoding: decoded.encoding" in code, relative_path
        assert "textDecodeLossy: decoded.lossy" in code, relative_path


def test_canvas_save_sends_original_encoding():
    """保存必须回传原编码，否则后端只能探头部，GBK 会被写成 UTF-8。"""
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")
    preview = _source("frontend/src/utils/workspaceFilePreview.ts")

    assert "textEncoding: previewTextEncoding.value" in canvas
    assert "payload.text_encoding = options.textEncoding" in preview


def test_canvas_blocks_save_when_decoding_lost_bytes():
    """lossy 解码（原始字节已丢）时必须禁用保存——写回只会固化乱码。"""
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "if (previewDecodeLossy.value) return false" in canvas
    assert "previewDecodeLossy" in canvas.split("const canSaveWorkspaceFile")[1][:400]


def test_error_detail_reader_handles_arraybuffer():
    """换了 responseType 之后错误体变成 ArrayBuffer，不还原就会丢掉后端 detail。"""
    code = _source("frontend/src/utils/httpErrorDetail.ts")

    assert "ArrayBuffer.isView" in code
    assert "instanceof ArrayBuffer" in code


# --------------------------------------------------------------------------- #
# 后端：预览声明真实编码、写入沿用原编码并拒绝乱码回写
# --------------------------------------------------------------------------- #


def test_preview_declares_detected_charset_instead_of_hardcoded_utf8():
    code = _source("app/api/v1/endpoints/fs.py")

    assert '_text_preview_media_type' in code
    assert 'media_type="text/plain; charset=utf-8"' not in code, (
        "GBK / UTF-16 文件会被这句谎话解成不可逆的 U+FFFD"
    )
    assert "detect_text_encoding" in code


def test_write_uses_original_encoding_and_keeps_utf8_out_of_the_hot_path():
    code = _source("app/api/v1/endpoints/fs.py")
    # 精确切出 write_file 的函数体：到下一个路由装饰器为止。
    # 不能用 `split("@router.put(")`——新建文件（create-entry）里的
    # `body.content.encode("utf-8")` 是正确的（新文件就是 UTF-8），会被误判成回退。
    write_block = re.split(r"\n@router\.", code.split("async def write_file(")[1], maxsplit=1)[0]

    # 不能再用 utf-8 硬编码覆盖
    assert 'body.content.encode("utf-8")' not in write_block
    assert "encode_text_with_encoding" in write_block
    # fail-closed：含 U+FFFD 而原文不含 → 拒写
    assert "REPLACEMENT_CHAR in body.content" in write_block
    assert "REPLACEMENT_CHAR not in original_text" in write_block
    # 二进制原子写：文本模式会把 \n 按平台改写，也会按 utf-8 重编码；同目录临时文件 + os.replace 防截断丢内容
    assert 'mode="wb"' in write_block
    assert "os.replace(tmp_path, writable_path)" in write_block


def test_frontend_and_backend_share_the_same_encoding_whitelist():
    """两边的编码标识必须一致，否则前端传的编码会被后端 400 拒掉。"""
    backend = _source("app/utils/text_encoding.py")
    frontend = _source("frontend/src/utils/textEncoding.ts")

    for name in ("utf-8", "utf-8-sig", "gb18030", "utf-16-le", "utf-16-be"):
        assert f'"{name}"' in backend, f"后端缺少编码 {name}"
        assert f"'{name}'" in frontend, f"前端缺少编码 {name}"

@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_decode_text_bytes_behaviour_via_node():
    """真跑一遍探测函数（与后端同一组样例），确认判定顺序没有漂移。"""
    output = _run_node("tests/frontend/text_encoding.mjs")
    assert "工作区文本解码探测测试全部通过" in output


def test_encoding_notice_excludes_readonly_compare_view():
    """对比视图没有保存能力，提示「保存时会保留原编码」会让人到处找按钮。"""
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "TEXT_ENCODING_NOTICE_TYPES: ReadonlySet<string> = new Set(['code', 'csv', 'html'])" in canvas
    assert "'compare'" not in canvas.split("TEXT_ENCODING_NOTICE_TYPES")[1].split("new Set(")[1].split(")")[0]


def test_csv_cannot_be_saved_before_or_after_failed_decode():
    """CSV 正文是异步取的：加载中/加载失败时 `editorContent` 为空、编码还是上一个文件的值。

    此时放行保存 = 用空内容或错编码覆盖原文件，必须拦下。
    """
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")
    save_guard = canvas.split("const canSaveWorkspaceFile = computed")[1][:900]

    assert "props.data?.type === 'csv' && (csvLoading.value || !!csvError.value)" in save_guard


def test_write_endpoint_prefers_original_bytes_over_wrong_client_hint():
    """后端不能被调用方传错编码带偏：检测结论可靠时以文件自身为准。"""
    code = _source("app/api/v1/endpoints/fs.py")

    assert "_encoding_detection_is_conclusive" in code
    # 同名编码也要用探测结果（它带着「原文有没有 BOM」的事实），异名才走「谁更可信」的判定
    assert "requested_encoding.name == detected_encoding.name" in code
    assert "_encoding_detection_is_conclusive(" in code
    # 全 ASCII 时不能否决调用方提示（只有画布知道全文是 GBK）
    assert "any(byte >= 0x80 for byte in head)" in code
    # 编码选定的三条分支必须都在 write_file 里
    write_block = re.split(r"\n@router\.", code.split("async def write_file(")[1], maxsplit=1)[0]
    assert "target_encoding = detected_encoding" in write_block


def test_bom_branches_use_strict_decoding():
    """BOM 只是编码声明，不是编码保证。

    「UTF-8 BOM + GBK 正文」若走非严格解码，会渲染成一片 U+FFFD 却不标 lossy：
    前端允许保存 → 原文被永久写死，而且后端「原文含 U+FFFD 才拒写」的比较也失效。
    """
    code = _source("frontend/src/utils/textEncoding.ts")

    assert "function decodeAsDeclared(" in code
    assert "decodeStrict(bytes, label)" in code
    # 三个 BOM 分支都必须走它，而不是直接 new TextDecoder(...).decode
    bom_calls = code.count("decodeAsDeclared(bytes,")
    assert bom_calls == 3, f"三个 BOM 分支都要走 decodeAsDeclared，实际 {bom_calls}"


def test_unexpected_input_is_treated_as_untrusted_not_empty_file():
    """拿不到字节时不能当成「空文件」放行保存（那等于一次保存清空原文件）。"""
    code = _source("frontend/src/utils/textEncoding.ts")

    assert "return null" in code.split("function toBytes")[1][:1200]
    assert "if (bytes === null)" in code
    assert "lossy: true" in code.split("if (bytes === null)")[1][:200]


def test_write_endpoint_refuses_files_that_are_already_undecodable():
    """原文件自身无法严格解码时拒写（比「新内容含 U+FFFD」更靠前的一道闸）。"""
    code = _source("app/api/v1/endpoints/fs.py")
    write_block = re.split(r"\n@router\.", code.split("async def write_file(")[1], maxsplit=1)[0]

    assert "original_lossy" in write_block
    assert "原文件的内容无法按其编码完整解码" in write_block
    # 截断读取时不能拿「头部像 UTF-8」否决调用方基于全文的结论
    assert "truncated=original_truncated" in write_block
