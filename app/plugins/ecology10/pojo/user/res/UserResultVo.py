"""与 Java ``UserResultVo`` 同构。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult
from app.plugins.ecology10.pojo.user.res.vo.UserInfoResult import (
    UserInfoResult,
)


class UserResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    data: Optional[List[UserInfoResult]] = None
    user: Optional[UserInfoResult] = None
