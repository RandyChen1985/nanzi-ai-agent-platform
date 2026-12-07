"""与 Java ``FlowSign`` 同构（关键字段 + extra）。"""

from __future__ import annotations

from typing import Any, Optional, Union

from pydantic import BaseModel, ConfigDict


class FlowSign(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: Optional[str] = None
    content: Optional[str] = None
    originContent: Optional[str] = None
    # 线上可能是毫秒时间戳 int，SDK 字段声明为 String
    addTime: Optional[Union[str, int]] = None
    stepName: Optional[str] = None
    nodeId: Optional[str] = None
    commentType: Optional[str] = None
    workflowId: Optional[str] = None
    commentor: Optional[Any] = None
