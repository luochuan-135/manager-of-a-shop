from pydantic import BaseModel
from pydantic import Field, field_validator


class QuerySchema(BaseModel):
    # A08-006: 限制入参长度；strip 后再校验，纯空白/空串也是 422。
    query: str = Field(..., min_length=1, max_length=2000)

    @field_validator("query", mode="before")
    @classmethod
    def _strip_query(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value
