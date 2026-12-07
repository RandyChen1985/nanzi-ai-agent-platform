"""与 Java ``FileVo`` 同构（本期 download 用到的字段）。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class FileVo(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    accessToken: Optional[str] = None
    userid: Optional[str] = None
    fileId: Optional[str] = None
    module: Optional[str] = None
