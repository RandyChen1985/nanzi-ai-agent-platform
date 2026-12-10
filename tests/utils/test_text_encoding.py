"""工作区文本编码工具的单元契约。

覆盖 ``app/utils/text_encoding.py`` 的三件事：判定、解码、按原编码写回。

为什么值得单独测：这套判定决定了「用户上传的 GBK CSV 会不会在画布上变成乱码、以及
保存时会不会被写坏」。判定顺序错一位（例如 GB18030 排在 UTF-8 前面）就会把正常
UTF-8 文件判成 GBK，而那种错误在界面上表现为「内容看着还行」，很难被发现。
"""

import pytest

from app.utils.text_encoding import (
    GB18030,
    REPLACEMENT_CHAR,
    TextEncodeError,
    TextEncoding,
    UTF8,
    decode_text_bytes,
    detect_text_encoding,
    encode_text_with_encoding,
    find_supported_encoding,
    looks_like_binary_text,
)

pytestmark = pytest.mark.no_infrastructure

GBK_SAMPLE = "姓名,部门,备注\n张三,研发部,测试中文\n"
UTF8_SAMPLE = "姓名,部门\n李四,产品部\n"


def test_gbk_is_detected_as_gb18030_superset():
    text, encoding, lossy = decode_text_bytes(GBK_SAMPLE.encode("gbk"))

    assert text == GBK_SAMPLE
    assert encoding.name == "gb18030"
    assert lossy is False


def test_utf8_is_not_misdetected_as_gb18030():
    # GB18030 几乎能把任意 UTF-8 字节解释成「合法」汉字，顺序反了这里就会挂
    assert detect_text_encoding(UTF8_SAMPLE.encode("utf-8")).name == "utf-8"


def test_bom_variants_are_recognized_and_stripped():
    utf8_bom = detect_text_encoding(b"\xef\xbb\xbf" + UTF8_SAMPLE.encode("utf-8"))
    assert utf8_bom.name == "utf-8-sig"
    text, _, _ = decode_text_bytes(b"\xef\xbb\xbf" + UTF8_SAMPLE.encode("utf-8"))
    assert text == UTF8_SAMPLE, "BOM 不得留在正文里（否则 CSV 表头会多一个不可见字符）"

    utf16_le = GBK_SAMPLE.encode("utf-16")  # Python 的 utf-16 会加 LE BOM
    assert detect_text_encoding(utf16_le).name == "utf-16-le"
    assert decode_text_bytes(utf16_le)[0] == GBK_SAMPLE


def test_bomless_utf16_is_not_swallowed_as_gbk():
    """无 BOM 的 UTF-16 必须在 UTF-8 判定之前拦下，否则会被当成「合法 UTF-8」放过去。

    UTF-16LE 的 ASCII 段（``n\\x00a\\x00``）本身就是合法 UTF-8；不拦就会得到一串带着
    \\u0000 的「文本」，用户再保存就按错的编码写坏文件。
    """
    raw = "name,dept\nzhang,rd\n".encode("utf-16-le")

    text, encoding, lossy = decode_text_bytes(raw)

    assert encoding.name == "utf-16-le"
    assert text == "name,dept\nzhang,rd\n"
    assert lossy is False


def test_truncated_prefix_at_multibyte_boundary_is_not_lossy():
    """截断点正好切在多字节序列中间时，**不能**判 lossy。

    `/fs/write` 会拒写 lossy 的原文，而它只读前 10MB——若这里误判，一个 10MB+ 的**正常**
    文件会在截断点恰好落在汉字中间时被永久禁止编辑（用户看不到任何原因）。
    """
    payload = b"a,b\n" * 8 + "姓名,部门\n".encode("gbk")
    cut = payload[: -len("姓名,部门\n".encode("gbk")) + 1]  # 只保留「姓」的首字节 0xD0

    text, _encoding, lossy = decode_text_bytes(cut, truncated=True)

    assert lossy is False, "截断造成的尾部残字节不算解码失败"
    assert REPLACEMENT_CHAR not in text

    # 同样一批字节，如果不声明「这是前缀」，就是真损坏 → 必须 lossy
    _text, _encoding2, lossy_whole = decode_text_bytes(cut, truncated=False)
    assert lossy_whole is True


def test_ansi_colored_log_is_not_treated_as_binary():
    """带 ANSI 颜色码的日志是正常文本，不能被判成二进制（否则 .log 无法编辑）。"""
    normal = "".join(
        "\x1b[32mINFO\x1b[0m 2026-12-10 09:00:00 service started\n" for _ in range(20)
    )
    dense = "".join("\x1b[1m\x1b[31mERR\x1b[0m\n" for _ in range(20))

    assert looks_like_binary_text(normal) is False
    assert looks_like_binary_text(dense) is False, "ESC 密度高也不算二进制（排除 \x1b 统计）"
    # 真二进制仍然识别得出来
    assert looks_like_binary_text("\x01\x02\x03" * 40) is True


def test_truncated_prefix_does_not_break_detection():
    """按上限截断读取时，末尾残字节不该被当成「编码不符」。"""
    payload = (UTF8_SAMPLE * 200).encode("utf-8")
    cut = payload[: len(payload) // 2 - 1]  # 切在多字节序列中间

    assert detect_text_encoding(cut, truncated=True).name == "utf-8"
    assert detect_text_encoding(GBK_SAMPLE.encode("gbk")[:-1], truncated=True).name == "gb18030"


def test_empty_input_defaults_to_utf8():
    text, encoding, lossy = decode_text_bytes(b"")

    assert text == ""
    assert encoding is UTF8
    assert lossy is False


def test_encode_round_trips_gbk_bytes_exactly():
    _, encoding, _ = decode_text_bytes(GBK_SAMPLE.encode("gbk"))

    assert encode_text_with_encoding(GBK_SAMPLE, encoding) == GBK_SAMPLE.encode("gbk")


def test_encode_keeps_bom_when_original_had_one():
    _, encoding, _ = decode_text_bytes(b"\xef\xbb\xbf" + UTF8_SAMPLE.encode("utf-8"))

    payload = encode_text_with_encoding(UTF8_SAMPLE, encoding)

    assert payload.startswith(b"\xef\xbb\xbf")
    assert payload == b"\xef\xbb\xbf" + UTF8_SAMPLE.encode("utf-8")


def test_encode_reports_unsupported_characters_instead_of_silently_switching():
    """编码不了就报错，不要静默改成 UTF-8——那会让文件对用户的 Excel 突然不可读。"""
    with pytest.raises(TextEncodeError) as excinfo:
        # 伪装成「只支持 ASCII」的编码，验证兜底路径真的会抛错
        encode_text_with_encoding("中文", TextEncoding("ascii", "ascii"))

    assert "无法表示" in str(excinfo.value)


def test_detection_never_produces_replacement_chars_for_real_text():
    for payload in (GBK_SAMPLE.encode("gbk"), UTF8_SAMPLE.encode("utf-8")):
        text, _, lossy = decode_text_bytes(payload)
        assert lossy is False
        assert REPLACEMENT_CHAR not in text


def test_find_supported_encoding_whitelist():
    assert find_supported_encoding("GB18030") is GB18030
    assert find_supported_encoding(" utf-8 ") is UTF8
    assert find_supported_encoding("latin-1") is None
    assert find_supported_encoding(None) is None
    assert find_supported_encoding("") is None


def test_real_text_is_not_flagged_as_binary():
    for sample in ("姓名,部门\n张三,研发部\n", "a\tb\r\n", "line1\nline2\t\x0c"):
        assert looks_like_binary_text(sample) is False, repr(sample)


def test_control_character_heavy_content_is_flagged_as_binary():
    """`.csv` 下塞二进制时 UTF-8 / GB18030 都可能「成功」解码出乱码。

    不识别的话画布会当正常文本展示并允许保存，一次保存就把原文件覆盖成乱码。
    """
    assert looks_like_binary_text("\x01\x02\x03" * 40) is True

    _text, _encoding, lossy = decode_text_bytes("\x01\x02\x03".encode("ascii") * 40)
    assert lossy is True, "疑似二进制的解码结果必须标记 lossy（调用方据此禁止写回）"


def test_short_control_character_sample_is_not_conclusive():
    # 样本太短时不下结论：一两个控制字符可能只是数据里的一列
    assert looks_like_binary_text("\x01abcdef") is False


def test_bom_with_non_utf8_body_is_lossy():
    """「UTF-8 BOM + GBK 正文」必须标 lossy。

    这是本模块最容易漏的一格：BOM 只是**声明**，不代表正文真是该编码。非严格解码会产出
    U+FFFD，若不标 lossy，前端就会允许保存，而 `/fs/write` 的「原文含 U+FFFD 才拒写」
    比较也会失效（原文容错解码本来就有 U+FFFD）——原文就此永久写坏。
    """
    raw = b"\xef\xbb\xbf" + ("姓名,部门,备注\n" * 10).encode("gbk")

    text, encoding, lossy = decode_text_bytes(raw)

    assert encoding.name == "utf-8-sig"
    assert lossy is True
    assert REPLACEMENT_CHAR in text


def test_matching_bom_is_not_flagged():
    text, encoding, lossy = decode_text_bytes(b"\xef\xbb\xbf" + "姓名,部门\n".encode("utf-8"))

    assert encoding.name == "utf-8-sig"
    assert lossy is False
    assert text == "姓名,部门\n"


def test_nul_is_a_binary_signal_regardless_of_length():
    # 真实文本里几乎不会出现 NUL；短串同样危险（短文件被放行照样会写坏原文件）
    assert looks_like_binary_text("a\x00b") is True
    _text, _encoding, lossy = decode_text_bytes(b"id\x00name")
    assert lossy is True


def test_bomless_utf16_is_written_back_without_adding_a_bom():
    """原文没有 BOM 时，编辑保存不能替它加一个。

    「无 BOM UTF-16」是启发式判出来的（不是在文件里看到的 BOM），把 BOM 写回去等于凭空
    改变文件字节——用户若用某种严格工具链读它，会突然多出一个 U+FEFF。
    """
    raw = "name,dept\nzhang,rd\n".encode("utf-16-le")

    _text, encoding, _lossy = decode_text_bytes(raw)

    assert encoding.name == "utf-16-le"
    assert encoding.bom == b"", "启发式判出的无 BOM UTF-16 不应带 BOM"
    assert encode_text_with_encoding("name,dept\nzhang,rd\n", encoding) == raw


def test_utf16_with_bom_keeps_its_bom():
    raw = "姓名,部门\n".encode("utf-16")  # Python 会写 LE BOM

    _text, encoding, _lossy = decode_text_bytes(raw)

    assert encoding.bom == b"\xff\xfe"
    assert encode_text_with_encoding("姓名,部门\n", encoding) == raw
