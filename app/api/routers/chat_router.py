import json
import uuid

from fastapi import APIRouter, Depends, Request
from starlette.responses import StreamingResponse

from app.agent.observability import classify_error, emit, redact_text
from app.api.deps import get_chat_service
from app.core.context import request_id_ctx_var
from app.core.logging import logger
from app.schemas.chat import QuerySchema

chat_router = APIRouter(prefix="/api")

SSE_ERROR_MESSAGE = "查询执行失败，请稍后重试。"


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    if value:
        return str(value)
    try:
        ctx_value = request_id_ctx_var.get()
    except LookupError:
        return None
    return str(ctx_value) if ctx_value is not None else None


@chat_router.post("/query")
async def date_query(query: QuerySchema, request: Request, chat_service=Depends(get_chat_service)):
    request_id = _request_id(request)
    thread_id = query.thread_id or uuid.uuid4().hex

    async def event_stream():
        try:
            async for chunk in chat_service.stream_chat(query.query, thread_id=thread_id):
                yield f"data: {json.dumps(chunk, ensure_ascii=False, default=str)}\n\n"
        except Exception as e:  # noqa: BLE001 - SSE 流内异常必须转为固定脱敏帧
            error_code = classify_error(e)
            detail = redact_text(str(e))
            logger.error(
                "SSE 查询流异常 error_code={} error_type={} error_sha256_12={}",
                error_code, type(e).__name__, detail.get("sha256_12"),
            )
            emit("query_error", step_id="chat_router", tool_name="api.query",
                 error_code=error_code, error_type=type(e).__name__,
                 error_len=detail.get("len"), error_sha256_12=detail.get("sha256_12"),
                 request_id=request_id, status="error")
            frame = {"error_code": error_code, "message": SSE_ERROR_MESSAGE}
            if request_id:
                frame["request_id"] = request_id
            yield f"data: {json.dumps(frame, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"X-Thread-ID": thread_id, "Cache-Control": "no-cache"},
    )
