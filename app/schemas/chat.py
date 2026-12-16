from pydantic import BaseModel
from pydantic import Field, field_validator


class QuerySchema(BaseModel):
    # A08-006: 限制入参长度；strip 后再校验，纯空白/空串也是 422。
    query: str = Field(..., min_length=1, max_length=2000)
    # T06: 可选会话 ID（不传时服务端生成并通过 X-Thread-ID 返回，单轮行为不变）
    thread_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("query", mode="before")
    @classmethod
    def _strip_query(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("thread_id", mode="before")
    @classmethod
    def _strip_thread_id(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value
