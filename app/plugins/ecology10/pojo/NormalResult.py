"""与 Java ``com.weaver.openapi.pojo.NormalResult`` 同构。"""

from __future__ import annotations

from typing import Optional, Union

from pydantic import BaseModel, ConfigDict


class NormalResult(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    # 线上常见 string "0"；SDK 侧多为 Integer
    errcode: Optional[Union[int, str]] = None
    errmsg: Optional[str] = None
    code: Optional[str] = None
    msg: Optional[str] = None


