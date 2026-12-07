"""与 Java ``com.weaver.openapi.pojo.MessageResult`` 同构。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict

from app.plugins.ecology10.pojo.NormalResult import NormalResult


class MessageResult(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    message: Optional[NormalResult] = None
