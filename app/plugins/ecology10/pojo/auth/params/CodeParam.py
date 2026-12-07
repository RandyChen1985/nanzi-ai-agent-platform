"""与 Java ``CodeParam`` 同构。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, model_validator


class CodeParam(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    corpId: Optional[str] = None
    responseType: Optional[str] = None
    state: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _from_java_positional(cls, data: Any) -> Any:
        if isinstance(data, (list, tuple)) and len(data) == 3:
            return {
                "corpId": data[0],
                "responseType": data[1],
                "state": data[2],
            }
        return data
