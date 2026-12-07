"""OpenAPI 详情/意见 → field_values / approval_values 组装。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_assemble_field_values_and_approval_from_openapi_shapes():
    from app.plugins.ecology10.assemble import (
        assemble_workflow_business_detail,
    )

    detail = {
        "workflowBaseInfo": {
            "requestId": "1302466935830953986",
            "requestName": "金山云借款流程-谢阅-2026-08-11",
            "requestNameTitle": "KSCJK2026081100195 - 借款: 20,000.00 CNY - 金山云借款流程-谢阅-2026-08-11",
            "currentNodeList": [{"nodeName": "发起节点"}],
        },
        "status": "发起节点",
        "formData": {
            "dataDetails": [
                {
                    "formField": {
                        "title": "借款公司",
                        "dataKey": "jkgs",
                        "componentKey": "Text",
                    },
                    "subForm": {"id": "main"},
                    "dataOptions": [{"content": "【3320】北京金山云网络技术有限公司"}],
                },
                {
                    "formField": {
                        "title": "借款金额",
                        "dataKey": "je",
                        "componentKey": "Number",
                    },
                    "subForm": {"id": "detail1", "name": "借款明细"},
                    "dataIndex": 1,
                    "dataOptions": [{"content": "20000.00"}],
                },
                {
                    "formField": {
                        "title": "费用项目",
                        "dataKey": "fyxm",
                        "componentKey": "Text",
                    },
                    "subForm": {"id": "detail1", "name": "借款明细"},
                    "dataIndex": 1,
                    "dataOptions": [{"content": "招待费"}],
                },
            ]
        },
    }
    logs = [
        {
            "content": "",
            "commentType": "submit",
            "commentName": "提交",
            "stepName": "发起节点",
            "addTime": 1691764654000,
            "commentor": {
                "name": "谢阅",
                "id": "1272310651894186249",
                "jobNum": "48145",
                "email": "xieyue1",
            },
            "attachments": [{"fileId": "f1", "name": "a.pdf"}],
        },
        {
            "content": "1",
            "commentType": "reject",
            "commentName": "退回",
            "stepName": "加签审批",
            "addTime": "2026-08-11 21:29:28",
            "commentor": {
                "name": "苏友鹏",
                "userid": "1272310651894186526",
                "jobNum": "62665",
                "email": "suyoupeng",
            },
            "attachments": [],
        },
    ]

    out = assemble_workflow_business_detail(detail, logs)
    assert out["errno"] == 10000
    assert out["errmsg"] == "OK"
    data = out["data"]
    assert data["requestid"] == "1302466935830953986"
    assert "KSCJK" in data["flow_name"] or "借款" in data["flow_name"]
    assert data["flow_node_name"] == "发起节点"
    assert data["field_values"]["借款公司"] == "【3320】北京金山云网络技术有限公司"
    assert isinstance(data["field_values"]["借款明细"], list)
    assert data["field_values"]["借款明细"][0]["借款金额"] == "20000.00"
    assert data["field_values"]["借款明细"][0]["费用项目"] == "招待费"

    ap0 = data["approval_values"][0]
    assert ap0["操作类型"] == "提交"
    assert ap0["操作人员"] == "谢阅"
    # Portal 键仍叫 user_code，值是员工 ID，不是工号
    assert ap0["user_code"] == "1272310651894186249"
    assert ap0["email"] == "xieyue1"
    assert ap0["节点名称"] == "发起节点"
    assert ap0["附件"][0]["fileId"] == "f1"
    assert data["approval_values"][1]["签字意见"] == "1"
    assert data["approval_values"][1]["操作类型"] == "退回"
    assert data["approval_values"][1]["user_code"] == "1272310651894186526"


def test_assemble_file_component_as_attachment_array():
    from app.plugins.ecology10.assemble import (
        assemble_workflow_business_detail,
    )

    detail = {
        "workflowBaseInfo": {"requestId": "r-att", "requestNameTitle": "借款"},
        "formData": {
            "dataDetails": [
                {
                    "formField": {
                        "title": "相关附件",
                        "componentKey": "FileComponent",
                        "type": "File",
                        "dataKey": "fj",
                    },
                    "dataOptions": [
                        {
                            "optionId": "f1",
                            "content": "a.log",
                            "type": "file",
                            "optionObj": {
                                "fileid": "f1",
                                "name": "a.log",
                                "size": 10,
                                "type": "text/plain",
                                "module": "workflow",
                            },
                        },
                        {
                            "optionId": "f2",
                            "content": "b.zip",
                            "type": "file",
                            "optionObj": {
                                "fileid": "f2",
                                "name": "b.zip",
                                "size": 20,
                                "extName": "zip",
                            },
                        },
                    ],
                }
            ]
        },
    }
    out = assemble_workflow_business_detail(detail, [])
    atts = out["data"]["field_values"]["相关附件"]
    assert isinstance(atts, list)
    assert len(atts) == 2
    assert atts[0] == {"文件ID": "f1", "文件名称": "a.log"}
    assert atts[1] == {"文件ID": "f2", "文件名称": "b.zip"}


def test_assemble_groups_subform_by_id_when_name_missing():
    """subForm 只有 id 时，表名来自调用方传入的 subFormTitle，不按列名猜。"""
    from app.plugins.ecology10.assemble import (
        assemble_workflow_business_detail,
        build_subform_title_map,
    )

    titles = build_subform_title_map(
        [
            {
                "subFormId": "1270397604800659457",
                "subFormTitle": "费用明细",
                "title": "费用项目",
            },
            {
                "subFormId": "1270460805303140352",
                "subFormTitle": "收款信息",
                "title": "收款人",
            },
        ]
    )
    detail = {
        "workflowBaseInfo": {"requestId": "r1", "requestNameTitle": "单"},
        "formData": {
            "form": {"id": "form1"},
            "dataDetails": [
                {
                    "formField": {"title": "申请人"},
                    "content": "贺安琪",
                },
                {
                    "formField": {"title": "费用项目"},
                    "subForm": {"id": "1270397604800659457", "delete": False},
                    "dataIndex": 1,
                    "dataOptions": [{"content": "差旅费-住宿费"}],
                },
                {
                    "formField": {"title": "实报金额"},
                    "subForm": {"id": "1270397604800659457"},
                    "dataIndex": 1,
                    "content": "25.00",
                },
                {
                    "formField": {"title": "费用项目"},
                    "subForm": {"id": "1270397604800659457"},
                    "dataIndex": 2,
                    "dataOptions": [{"content": "差旅费-非住宿"}],
                },
                {
                    "formField": {"title": "实报金额"},
                    "subForm": {"id": "1270397604800659457"},
                    "dataIndex": 2,
                    "content": "25.00",
                },
                {
                    "formField": {"title": "收款人"},
                    "subForm": {"id": "1270460805303140352"},
                    "dataIndex": 1,
                    "dataOptions": [{"content": "贺安琪"}],
                },
            ],
        },
    }
    out = assemble_workflow_business_detail(detail, [], subform_titles=titles)
    fv = out["data"]["field_values"]
    assert fv["申请人"] == "贺安琪"
    assert isinstance(fv["费用明细"], list)
    assert len(fv["费用明细"]) == 2
    assert fv["费用明细"][0]["费用项目"] == "差旅费-住宿费"
    assert fv["费用明细"][1]["费用项目"] == "差旅费-非住宿"
    assert fv["收款信息"][0]["收款人"] == "贺安琪"


def test_assemble_keeps_subform_id_without_title_map():
    """无 subFormTitle 映射时不得按列名猜「费用明细」等固定名，保留 subForm.id。"""
    from app.plugins.ecology10.assemble import (
        assemble_workflow_business_detail,
    )

    detail = {
        "workflowBaseInfo": {"requestId": "r2", "requestNameTitle": "任意流程"},
        "formData": {
            "dataDetails": [
                {
                    "formField": {"title": "费用项目"},
                    "subForm": {"id": "custom-sub-1"},
                    "dataIndex": 1,
                    "dataOptions": [{"content": "差旅费"}],
                },
                {
                    "formField": {"title": "实报金额"},
                    "subForm": {"id": "custom-sub-1"},
                    "dataIndex": 1,
                    "content": "10.00",
                },
            ],
        },
    }
    fv = assemble_workflow_business_detail(detail, [])["data"]["field_values"]
    assert "费用明细" not in fv
    assert isinstance(fv["custom-sub-1"], list)
    assert fv["custom-sub-1"][0]["费用项目"] == "差旅费"


@pytest.mark.asyncio
async def test_fetch_workflow_business_detail_calls_openapi(monkeypatch):
    from app.plugins.ecology10 import assemble as assemble_mod
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.pojo.flow.res.FlowSignResultVo import (
        FlowSignResultVo,
    )
    from app.plugins.ecology10.pojo.flow.res.WorkFlowRequestInfoResultVo import (
        WorkFlowRequestInfoResultVo,
    )
    from app.plugins.ecology10.pojo.flow.res.vo.WorkFlowRequestInfo import (
        WorkFlowRequestInfo,
    )

    async def fake_detail(flowVo, host, headers=None, *, transport=None):
        return WorkFlowRequestInfoResultVo(
            message=None,
            data=WorkFlowRequestInfo(
                status="节点A",
                workflowBaseInfo={
                    "requestId": flowVo.requestId,
                    "requestNameTitle": "标题A",
                    "currentNodeList": [{"nodeName": "节点A"}],
                },
                formData={"dataDetails": []},
            ),
        )

    async def fake_log(flowVo, host, headers=None, *, transport=None):
        return FlowSignResultVo(message=None, data=[])

    monkeypatch.setattr(
        "app.plugins.ecology10.service.FlowService.FlowService.getWorkflowRequestV1",
        fake_detail,
    )
    monkeypatch.setattr(
        "app.plugins.ecology10.service.FlowService.FlowService.getRequestLogV1",
        fake_log,
    )

    out = await assemble_mod.fetch_workflow_business_detail(
        FlowVo(accessToken="t", userid="u", requestId="rid-1"),
        "https://h",
        {},
    )
    assert out["data"]["requestid"] == "rid-1"
    assert out["data"]["flow_name"] == "标题A"
    assert out["data"]["flow_node_name"] == "节点A"
