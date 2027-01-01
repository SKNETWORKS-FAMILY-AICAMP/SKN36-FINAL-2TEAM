from typing import Literal

from pydantic import Field

from app.schemas.common import BaseSchema


class Message(BaseSchema):
    id: str = Field(min_length=1)
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1)