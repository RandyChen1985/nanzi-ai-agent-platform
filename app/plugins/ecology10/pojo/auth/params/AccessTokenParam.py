"""与 Java ``AccessTokenParam`` 同构。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, model_validator


class AccessTokenParam(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    appKey: Optional[str] = None
    appSecret: Optional[str] = None
    grantType: Optional[str] = None
    code: Optional[str] = None
    refreshToken: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _from_java_positional(cls, data: Any) -> Any:
        if isinstance(data, (list, tuple)):
            if len(data) == 4:
                return {
                    "appKey": data[0],
                    "appSecret": data[1],
                    "grantType": data[2],
                    "code": data[3],
                }
            if len(data) == 2:
                return {"grantType": data[0], "refreshToken": data[1]}
        return data
