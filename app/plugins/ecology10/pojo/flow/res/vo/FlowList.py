"""与 Java ``FlowList`` 同构（关键字段 + extra）。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class FlowList(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    requestid: Optional[str] = None
    requestname: Optional[str] = None
    flowStatus: Optional[int] = None
    creatorId: Optional[str] = None
    creatorName: Optional[str] = None
    createTime: Optional[str] = None
    receiveTime: Optional[str] = None
    lastOperatorId: Optional[str] = None
