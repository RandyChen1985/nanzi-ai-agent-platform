"""与 Java ``FlowRequestResultVo`` 同构。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict

from app.plugins.ecology10.pojo.flow.res.vo.FlowMessage import FlowMessage


class FlowRequestResultVo(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    message: Optional[FlowMessage] = None
