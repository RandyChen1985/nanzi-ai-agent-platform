"""工作区文本文件的「非 UTF-8 编码」契约。

背景（用户反馈的真实故障）：本地是 GBK 的 CSV 上传到工作区后，画布预览时中文变成
一串 ``�``；用户在画布点「编辑」保存，那份乱码被写回原文件，原文永久丢失。

根因是三层叠加：

1. ``/fs/preview`` 对文本硬编码 ``charset=utf-8``，而 ``FileResponse`` 是原样发送
   字节、不做转码——响应头对 GBK 文件说了谎；
2. 前端按 UTF-8 解码，GBK 中文变成 U+FFFD（替换字符，**不可逆**）；
3. ``/fs/write`` 用 ``content.encode("utf-8")`` 直接覆盖，把不可逆的乱码固化进文件。

本文件锁定修复后的语义：

- 预览不再声明 charset（客户端自己按字节探测编码）；
- 写入**沿用原文件编码**：GBK 文件保存后仍是 GBK，用户下载回 Excel 打开不乱码；
- 含 U+FFFD 而原文不含的内容一律拒写（fail-closed），绝不让「保存一次就永久损坏」
  再发生一次。
"""

import os

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.utils.fs_access import get_user_private_workspace_root

GBK_CSV = "姓名,部门,备注\n张三,研发部,测试中文\n"
UTF8_TEXT = "姓名,部门\n李四,产品部\n"


async def _workspace_dir(client: AsyncClient, api_key: str) -> str:
    """经 auth/me 取当前用户私有工作区根，避免在测试里猜 user_key 组成。"""
    me_resp = await client.get("/api/portal/auth/me", headers={"X-API-Key": api_key})
    assert me_resp.status_code == 200, me_resp.text
    workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
    assert workspace_root
    os.makedirs(workspace_root, exist_ok=True)
    return workspace_root


def _write_bytes(directory: str, name: str, payload: bytes) -> str:
    os.makedirs(directory, exist_ok=True)
    target = os.path.join(directory, name)
    with open(target, "wb") as handle:
        handle.write(payload)
    return target


@pytest.mark.asyncio
async def test_preview_stops_claiming_utf8_for_gbk_file(db_session, valid_api_key):
    """预览必须原样返回 GBK 字节，且**不得**声明 ``charset=utf-8``。

    声明 utf-8 会让浏览器 / XHR 直接在解码阶段把中文替换成 U+FFFD，客户端再也无法
    拿原始字节做编码探测。
    """
    gbk_bytes = GBK_CSV.encode("gbk")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-gbk-preview"), "报表.csv", gbk_bytes)

        resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": target},
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code == 200, resp.text
    assert resp.content == gbk_bytes, "预览必须原样透出原始字节，不做任何转码"
    content_type = resp.headers.get("content-type", "").lower()
    assert content_type.startswith("text/plain")
    # 关键：绝不能说成 utf-8。GBK 字节 + charset=utf-8 会让浏览器/ XHR 把中文解成
    # U+FFFD（不可逆），客户端连原始字节都拿不回来。
    assert "charset=utf-8" not in content_type, (
        "文件实际是 GBK，声明 charset=utf-8 等于对客户端说谎"
    )
    assert "charset=gb18030" in content_type, (
        "应声明真实编码，让「直接打开预览链接」的宿主也能正确显示"
    )


@pytest.mark.asyncio
async def test_write_keeps_original_gbk_encoding(db_session, valid_api_key):
    """编辑 GBK 文件后按原编码写回：字节仍是 GBK，不是 UTF-8。

    否则用户把文件下载回去用 Excel 双击打开又是一片乱码（Excel 只认 BOM）。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-gbk-write"), "报表.csv", GBK_CSV.encode("gbk")
        )
        edited = "姓名,部门,备注\n张三,研发部,改过的内容\n"

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": edited, "text_encoding": "gb18030"},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["encoding"] == "gb18030"

        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored == edited.encode("gbk"), "GBK 文件保存后必须仍是 GBK 字节"
    assert stored.decode("gbk") == edited
    # 反向验证：如果被偷偷写成 UTF-8，中文在这里会解码失败
    with pytest.raises(UnicodeDecodeError):
        stored.decode("utf-8")


@pytest.mark.asyncio
async def test_write_detects_original_encoding_without_client_hint(db_session, valid_api_key):
    """调用方不传 ``text_encoding`` 时（旧前端 / 其它客户端），服务端自己探测原编码。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-gbk-autodetect"), "报表.csv", GBK_CSV.encode("gbk")
        )
        edited = "姓名,部门,备注\n王五,财务部,自动探测\n"

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": edited},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["encoding"] == "gb18030"

        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored == edited.encode("gbk")


@pytest.mark.asyncio
async def test_write_rejects_replacement_chars_when_original_had_none(db_session, valid_api_key):
    """核心防护：把 U+FFFD 乱码写回去必须被拒，且原文件一个字节都不能动。"""
    original = GBK_CSV.encode("gbk")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-gbk-guard"), "报表.csv", original)

        # 模拟「画布按 UTF-8 误解码后保存」：GBK 中文全变成替换字符
        garbled = GBK_CSV.encode("gbk").decode("utf-8", errors="replace")

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": garbled, "text_encoding": "gb18030"},
            headers={"X-API-Key": valid_api_key},
        )

        with open(target, "rb") as handle:
            after = handle.read()

    assert resp.status_code == 409, resp.text
    assert "U+FFFD" in resp.json()["detail"]
    assert after == original, "拒写时原文件必须保持原样（一个字都不能被覆盖）"
    assert after.decode("gbk") == GBK_CSV


@pytest.mark.asyncio
async def test_write_allows_replacement_char_that_already_existed(db_session, valid_api_key):
    """原文本来就含 U+FFFD 时不应误伤：用户只是在编辑一份已含替换字符的文件。"""
    already_dirty = "姓名,备注\n张三,\ufffd坏数据\n"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-fffd-existing"),
            "data.txt",
            already_dirty.encode("utf-8"),
        )

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": already_dirty, "text_encoding": "utf-8"},
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_write_utf8_file_stays_utf8(db_session, valid_api_key):
    """回归护栏：UTF-8 文件（绝大多数场景）行为不变。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-utf8-write"), "名单.csv", UTF8_TEXT.encode("utf-8")
        )

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": UTF8_TEXT, "text_encoding": "utf-8"},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["encoding"] == "utf-8"

        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored == UTF8_TEXT.encode("utf-8")


@pytest.mark.asyncio
async def test_write_round_trips_utf8_bom(db_session, valid_api_key):
    """原文件带 UTF-8 BOM 时要保留 BOM，否则用户下载回去 Excel 又认不出编码。"""
    payload = b"\xef\xbb\xbf" + UTF8_TEXT.encode("utf-8")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-bom-write"), "名单.csv", payload)
        edited = "姓名,部门\n赵六,运营部\n"

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": edited, "text_encoding": "utf-8-sig"},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored.startswith(b"\xef\xbb\xbf"), "BOM 必须原样保留"
    assert stored == b"\xef\xbb\xbf" + edited.encode("utf-8")


@pytest.mark.asyncio
async def test_write_rejects_unknown_encoding_name(db_session, valid_api_key):
    """编码名走白名单：不能拿任意字符串去调 codec。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-bad-encoding"), "a.txt", b"hello\n"
        )

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": "hello\n", "text_encoding": "latin-1"},
            headers={"X-API-Key": valid_api_key},
        )

        with open(target, "rb") as handle:
            stored = handle.read()

    assert resp.status_code == 400, resp.text
    assert "不支持的目标编码" in resp.json()["detail"]
    assert stored == b"hello\n"

@pytest.mark.asyncio
async def test_preview_declares_utf8_charset_for_utf8_file(db_session, valid_api_key):
    """UTF-8 文件（绝大多数场景）仍应声明 utf-8，别因为修 GBK 把常规路径带偏。"""
    payload = UTF8_TEXT.encode("utf-8")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-utf8-preview"), "名单.csv", payload)

        resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": target},
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code == 200, resp.text
    assert resp.content == payload
    assert "charset=utf-8" in resp.headers.get("content-type", "").lower()


@pytest.mark.asyncio
async def test_write_trusts_original_bytes_when_client_encoding_is_wrong(
    db_session, valid_api_key
):
    """调用方传了错编码时以原文件为准。

    画布的编码状态是组件级 ref，切换面板或 CSV 加载失败时可能残留上一个文件的值。
    若任由这个值生效，GBK 文件会被写成 UTF-8（用户下载回 Excel 又是乱码）。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-gbk-wrong-hint"), "报表.csv", GBK_CSV.encode("gbk")
        )
        edited = "姓名,部门,备注\n孙七,客服部,编码纠正\n"

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": edited, "text_encoding": "utf-8"},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        # 传的是 utf-8，但文件实际是 GBK → 必须按 GBK 写回
        assert resp.json()["data"]["encoding"] == "gb18030"

        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored == edited.encode("gbk")


@pytest.mark.asyncio
async def test_write_all_ascii_file_follows_client_encoding_hint(db_session, valid_api_key):
    """全 ASCII 文件两种编码下字节相同，此时**不能**用「探测到 utf-8」否决调用方的提示。

    这正是「头部 10MB 全是英文、后面才是中文」的 GBK 文件：服务端只探头部，只有画布
    知道全文是 GBK。若这里否决掉提示，保存就会把后面的 GBK 字节写成 UTF-8。
    """
    ascii_only = b"name,dept\nzhang,rd\n"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-ascii-hint"), "名单.csv", ascii_only
        )
        edited = "name,dept\nli,ops\n"

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": edited, "text_encoding": "gb18030"},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        # 全 ASCII 时探测不出差别，按调用方提示写（GBK 与 UTF-8 字节一致）
        assert resp.json()["data"]["encoding"] == "gb18030"

        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored == edited.encode("gbk") == edited.encode("utf-8")


@pytest.mark.asyncio
async def test_write_rejects_editing_a_file_that_is_already_undecodable(db_session, valid_api_key):
    """原文件自身就无法按其编码解码（BOM 说 UTF-8、正文是 GBK）时一律拒写。

    这类文件的「原文」在容错解码下本来就含 U+FFFD，所以「新内容含 U+FFFD 而原文不含」
    那条比较会失效——必须在更靠前的地方拦住，否则一次保存就把原始 GBK 字节写死。
    """
    broken = b"\xef\xbb\xbf" + ("姓名,部门,备注\n" * 10).encode("gbk")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-broken-file"), "坏文件.csv", broken)

        # 编辑后的内容本身是干净的（不含 U+FFFD），依然要拒——因为原文已不可还原
        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": "姓名,部门\n张三,研发部\n", "text_encoding": "utf-8"},
            headers={"X-API-Key": valid_api_key},
        )

        with open(target, "rb") as handle:
            after = handle.read()

    assert resp.status_code == 409, resp.text
    assert "无法按其编码完整解码" in resp.json()["detail"]
    assert after == broken, "拒写时原文件一个字节都不能动"


@pytest.mark.asyncio
async def test_write_rejects_binary_content_under_text_extension(db_session, valid_api_key):
    """`.csv` 扩展名下塞二进制：不许当文本覆盖写。"""
    binary = b"PK\x03\x04" + bytes(range(0, 32)) * 8

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-binary-csv"), "其实是压缩包.csv", binary)

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": "a,b\n1,2\n", "text_encoding": "utf-8"},
            headers={"X-API-Key": valid_api_key},
        )

        with open(target, "rb") as handle:
            after = handle.read()

    assert resp.status_code == 409, resp.text
    assert after == binary


@pytest.mark.asyncio
async def test_preview_omits_charset_when_prefix_is_pure_ascii(db_session, valid_api_key):
    """前缀全 ASCII 时不声明 charset。

    UTF-8 与 GBK 的 ASCII 字节完全一样，探测结果没有区分力（也常见于「前几十 KB 是英文、
    后面才是中文」的大文件）。此时宁可不声明，让浏览器自己试探；声明错了反而会照错解。
    """
    payload = b"id,name\n1,zhang\n2,li\n"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(
            os.path.join(workspace_root, "conv-ascii-preview"), "名单.csv", payload
        )

        resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": target},
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code == 200, resp.text
    assert resp.content == payload
    assert "charset" not in resp.headers.get("content-type", "").lower()


@pytest.mark.asyncio
async def test_write_of_large_file_truncated_mid_character_is_allowed(
    db_session, valid_api_key, monkeypatch
):
    """截断点落在汉字中间的大文件，必须仍可保存（不能因为误判 lossy 被永久禁止编辑）。

    真实场景：`ORIGINAL_TEXT_SCAN_BYTES` 是 10MB，>10MB 的 GBK 文件有 2/3 概率被切在多字节
    序列中间。这里把上限调小到几十字节来模拟同一种情形，避免测试里真造 10MB 文件。
    """
    from app.api.v1.endpoints import fs as fs_module

    monkeypatch.setattr(fs_module, "ORIGINAL_TEXT_SCAN_BYTES", 32)

    # 关键：让 head = payload[:32] 的**最后一个字节正好是「姓」的首字节 0xD0**，
    # 否则截断没落在多字节序列中间，这条用例就测不到任何东西（曾经就是假绿的）。
    payload = b"a" * 31 + "姓名,部门\n".encode("gbk")
    head = payload[:32]
    assert head[-1:] == b"\xd0", "构造错误：截断点必须落在多字节序列中间"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace_root = await _workspace_dir(client, valid_api_key)
        target = _write_bytes(os.path.join(workspace_root, "conv-large-cut"), "大报表.csv", payload)
        edited = "姓名,部门\n张三,研发部\n"

        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": edited, "text_encoding": "gb18030"},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 200, resp.text
        with open(target, "rb") as handle:
            stored = handle.read()

    assert stored == edited.encode("gbk")
