"""pathdef OpenAPI ``getBaseInfoByCondition`` 返回体（非 Java FlowService 表面）。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult


class BaseInfoItemVo(BaseModel):
    """工作流基础信息关键字段；上游多余字段丢弃。"""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: Optional[str] = None
    workflowName: Optional[str] = None
    workflowDesc: Optional[str] = None
    workflowType: Optional[str] = None
    workflowTypeName: Optional[str] = None
    status: Optional[str] = None


class BaseInfoByConditionResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    baseInfoList: Optional[List[BaseInfoItemVo]] = None
