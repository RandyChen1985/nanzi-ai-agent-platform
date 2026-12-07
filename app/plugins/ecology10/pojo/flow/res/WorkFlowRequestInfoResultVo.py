"""与 Java ``WorkFlowRequestInfoResultVo`` 同构。"""

from __future__ import annotations

from typing import Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult
from app.plugins.ecology10.pojo.flow.res.vo.WorkFlowRequestInfo import (
    WorkFlowRequestInfo,
)


class WorkFlowRequestInfoResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    data: Optional[WorkFlowRequestInfo] = None
