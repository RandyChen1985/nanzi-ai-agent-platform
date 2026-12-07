"""与 Java ``FlowMessage`` 同构（提交/退回 message）。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class FlowMessage(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    errcode: Optional[int] = None
    errmsg: Optional[str] = None
    code: Optional[str] = None
    msg: Optional[str] = None
