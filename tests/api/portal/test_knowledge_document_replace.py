"""同名上传的「替换」流程。

顺序必须是：旧文档让出原名 → 上传新文件 → 新文档改名回旧名 → 删旧文档 → 解析。

RAGFlow 1.x 不允许把文档改名成同库内已有的名字（duplicated document name），
而替换时旧文档还占着原名，所以新文件上传后不能直接改回旧名，必须先把旧文档
改成保留扩展名的临时名。反过来先删旧再传一旦上传失败，用户就直接失去文档；
删旧失败必须回滚掉新文件并把旧文档名改回原名，否则库里同时躺着两个。

解析失败是唯一不回滚的情况：旧文档已经删了，再删新的等于两个都没，
只能让用户手动重试解析。
"""

from types import SimpleNamespace

import pytest

from app.api.portal.endpoints import ragflow

pytestmark = pytest.mark.no_infrastructure


class _FakeUpload:
    def __init__(self, filename: str, payload: bytes = b"content"):
        self.filename = filename
        self.content_type = "application/pdf"
        self.size = len(payload)
        self._payload = payload
        self._read = False

    async def read(self, size: int = -1):
        if self._read:
            return b""
        self._read = True
        return self._payload


def _fake_request():
    return SimpleNamespace(method="POST", client=SimpleNamespace(host="127.0.0.1"))


class _FakeClient:
    calls: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def list_documents(self, dataset_id, page_size=100, **kwargs):
        _FakeClient.calls.append(("list", dataset_id))
        return list(_FakeClient.existing)

    async def upload_document(self, dataset_id, file_name, blob, content_type="x"):
        _FakeClient.calls.append(("upload", file_name))
        if _FakeClient.fail_on == "upload":
            raise RuntimeError("upload failed")
        # None = 旧名已空出，RAGFlow 保留上传文件名；显式值模拟 RAGFlow 仍加后缀
        return {"id": "new-doc", "name": _FakeClient.upload_name or file_name}

    async def update_document(self, dataset_id, document_id, **kwargs):
        _FakeClient.calls.append(("update", document_id, kwargs))
        if _FakeClient.fail_on == "update":
            raise RuntimeError("update failed")
        if _FakeClient.fail_on == "update_new" and document_id == "new-doc":
            raise RuntimeError("update new failed")
        if _FakeClient.fail_on == "update_old" and document_id == "old-doc":
            raise RuntimeError("update old failed")
        return {"id": document_id}

    async def delete_documents(self, dataset_id, document_ids):
        _FakeClient.calls.append(("delete", tuple(document_ids)))
        if _FakeClient.fail_on == "delete":
            raise RuntimeError("delete failed")

    async def parse_documents(self, dataset_id, document_ids):
        _FakeClient.calls.append(("parse", tuple(document_ids)))
        if _FakeClient.fail_on == "parse":
            raise RuntimeError("parse failed")


async def _allow(*args, **kwargs):
    return None


def _patch(monkeypatch, audit: dict | None = None):
    _FakeClient.calls = []
    _FakeClient.existing = [{"id": "old-doc", "name": "制度手册.pdf"}]
    _FakeClient.fail_on = None
    _FakeClient.upload_name = None

    monkeypatch.setattr(ragflow, "require_element_permission", _allow)
    monkeypatch.setattr(ragflow, "require_dataset_content_write_access", _allow)
    monkeypatch.setattr(ragflow, "RagFlowClient", _FakeClient)

    async def fake_audit(request, user, action, status_code, payload_, error_message=None, started_at=None):
        if audit is not None:
            audit.update(
                action=action,
                status_code=status_code,
                payload=payload_,
                error_message=error_message,
            )

    monkeypatch.setattr(ragflow, "record_knowledge_audit", fake_audit)


async def _replace():
    return await ragflow.replace_dataset_document(
        dataset_id="ds-1",
        request=_fake_request(),
        file=_FakeUpload("制度手册.pdf"),
        old_document_id="old-doc",
        user={"user_id": 1, "user_name": "alice", "role": "user"},
        db=SimpleNamespace(),
    )


@pytest.mark.asyncio
async def test_replace_releases_old_name_before_upload(monkeypatch):
    audit: dict = {}
    _patch(monkeypatch, audit)

    res = await _replace()

    assert res["code"] == 0
    assert res["data"]["id"] == "new-doc"
    kinds = [call[0] for call in _FakeClient.calls]
    # 旧文档先改成临时名让出原名，新文件就位后才删旧
    assert kinds == ["list", "update", "upload", "delete", "parse"]

    old_alias = _FakeClient.calls[1][2]["name"]
    assert old_alias != "制度手册.pdf"
    assert old_alias.endswith(".pdf")
    assert "replacing" in old_alias
    assert _FakeClient.calls[2][1] == "制度手册.pdf"
    assert _FakeClient.calls[3] == ("delete", ("old-doc",))
    assert _FakeClient.calls[4] == ("parse", ("new-doc",))
    assert audit["action"] == "documents:replace"
    assert audit["payload"]["old_document_id"] == "old-doc"
    assert audit["payload"]["new_document_id"] == "new-doc"


@pytest.mark.asyncio
async def test_replace_renames_new_document_when_ragflow_keeps_suffix(monkeypatch):
    """旧名已空出，但 RAGFlow 仍把新文件存成 "(1)"：这时改名不应再撞重名。"""
    _patch(monkeypatch)
    _FakeClient.upload_name = "制度手册(1).pdf"

    res = await _replace()

    assert res["code"] == 0
    assert _FakeClient.calls[3] == ("update", "new-doc", {"name": "制度手册.pdf"})
    assert [call[0] for call in _FakeClient.calls] == [
        "list", "update", "upload", "update", "delete", "parse",
    ]


@pytest.mark.asyncio
async def test_replace_rejects_unknown_old_document(monkeypatch):
    _patch(monkeypatch)

    with pytest.raises(ragflow.HTTPException) as exc:
        await ragflow.replace_dataset_document(
            dataset_id="ds-1",
            request=_fake_request(),
            file=_FakeUpload("制度手册.pdf"),
            old_document_id="doc-from-another-dataset",
            user={"user_id": 1, "role": "user"},
            db=SimpleNamespace(),
        )

    assert exc.value.status_code == 404
    # 不能借"替换"删别的库（或已不存在）的文档
    assert [call[0] for call in _FakeClient.calls] == ["list"]


@pytest.mark.asyncio
async def test_replace_rolls_back_when_delete_fails(monkeypatch):
    _patch(monkeypatch)
    _FakeClient.fail_on = "delete"

    with pytest.raises(RuntimeError):
        await _replace()

    # 删旧失败：先删新释放正名，再把旧文档改回原名并保留它
    assert _FakeClient.calls[-3:] == [
        ("delete", ("old-doc",)),
        ("delete", ("new-doc",)),
        ("update", "old-doc", {"name": "制度手册.pdf"}),
    ]


@pytest.mark.asyncio
async def test_replace_restores_old_name_when_upload_fails(monkeypatch):
    _patch(monkeypatch)
    _FakeClient.fail_on = "upload"

    with pytest.raises(RuntimeError):
        await _replace()

    # 新文件没上传成功：没有新文档要删，但旧文档必须改回原名
    assert _FakeClient.calls[-1] == ("update", "old-doc", {"name": "制度手册.pdf"})
    assert [call[0] for call in _FakeClient.calls] == ["list", "update", "upload", "update"]


@pytest.mark.asyncio
async def test_replace_rolls_back_new_document_when_rename_fails(monkeypatch):
    _patch(monkeypatch)
    _FakeClient.fail_on = "update_new"
    _FakeClient.upload_name = "制度手册(1).pdf"

    with pytest.raises(RuntimeError):
        await _replace()

    assert _FakeClient.calls[-2:] == [
        ("delete", ("new-doc",)),
        ("update", "old-doc", {"name": "制度手册.pdf"}),
    ]


@pytest.mark.asyncio
async def test_replace_aborts_before_upload_when_old_rename_fails(monkeypatch):
    _patch(monkeypatch)
    _FakeClient.fail_on = "update_old"

    with pytest.raises(RuntimeError):
        await _replace()

    # 旧文档改名失败就不继续上传；回滚再尝试恢复原名（幂等，失败只记日志）
    kinds = [call[0] for call in _FakeClient.calls]
    assert kinds == ["list", "update", "update"]
    assert _FakeClient.calls[-1] == ("update", "old-doc", {"name": "制度手册.pdf"})


@pytest.mark.asyncio
async def test_replace_does_not_roll_back_when_parse_fails(monkeypatch):
    """旧文档已删、新文档已就位：这时再删新的等于两个都没。"""
    _patch(monkeypatch)
    _FakeClient.fail_on = "parse"

    res = await _replace()

    assert res["code"] == 0
    deletes = [call for call in _FakeClient.calls if call[0] == "delete"]
    assert deletes == [("delete", ("old-doc",))]
    # 不回滚：旧文档名没有被改回原名（它已经被删了）
    renames = [
        call for call in _FakeClient.calls
        if call[0] == "update" and call[2].get("name") == "制度手册.pdf"
    ]
    assert renames == []


def test_replacement_alias_keeps_extension_and_name_limit():
    long_name = "制" * 250 + ".pdf"

    alias = ragflow._replacement_alias_name(long_name, [])

    assert alias.endswith(".pdf")
    assert len(alias) <= 255
    assert alias != long_name


def test_replacement_alias_skips_names_already_taken(monkeypatch):
    tokens = iter(["aaaaaaaa", "bbbbbbbb"])
    monkeypatch.setattr(
        ragflow.uuid, "uuid4", lambda: SimpleNamespace(hex=next(tokens))
    )

    alias = ragflow._replacement_alias_name(
        "制度手册.pdf", [{"name": "制度手册(replacing-aaaaaaaa).pdf"}]
    )

    assert alias == "制度手册(replacing-bbbbbbbb).pdf"
