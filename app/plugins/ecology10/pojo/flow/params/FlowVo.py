"""与 Java ``FlowVo`` 同构（本期方法用到的字段；其余可扩展）。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class FlowVo(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    accessToken: Optional[str] = None
    userid: Optional[str] = None
    requestId: Optional[str] = None
    pageNo: Optional[str] = None
    pageSize: Optional[str] = None
    condition: Optional[Any] = None
    remark: Optional[str] = None
    formData: Optional[Any] = None
    otherParams: Optional[Any] = None
    workflowId: Optional[str] = None
    needNextNode: Optional[Any] = None
    needRejectLink: Optional[Any] = None
    nodeId: Optional[str] = None
    workflowType: Optional[Any] = None
    workflowName: Optional[str] = None
    status: Optional[Any] = None
