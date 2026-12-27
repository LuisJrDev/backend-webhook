import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.bot import Bot
from app.external_api import BASE_URL, TIMEOUT_SECONDS, CustomerApi
from app.logs import setup_logging
from app.schemas import ConversationResponse, IncomingMessage, Phone, WebhookResponse

setup_logging()
logger = logging.getLogger("webhook")


def create_app(transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """`transport` permite simular la API externa en las pruebas."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(
            base_url=BASE_URL, timeout=TIMEOUT_SECONDS, transport=transport
        ) as client:
            app.state.bot = Bot(CustomerApi(client))
            yield

    app = FastAPI(title="Webhook API", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        # FastAPI responde 422 por defecto; el diseño define 400
        if any(e["type"] == "json_invalid" for e in error.errors()):
            detail = "El cuerpo no es un JSON válido"
        else:
            fields = ", ".join(str(e["loc"][-1]) for e in error.errors())
            detail = f"Campos faltantes o inválidos: {fields}"
        logger.warning("Petición rechazada: %s", detail)
        return JSONResponse(status_code=400, content={"detail": detail})

    @app.exception_handler(Exception)
    async def internal_error(request: Request, error: Exception):
        return JSONResponse(status_code=500, content={"detail": "Error interno"})

    @app.get("/")
    def health_check():
        return {"status": "ok"}

    @app.post("/webhook")
    async def webhook(message: IncomingMessage, request: Request) -> WebhookResponse:
        result = await request.app.state.bot.handle(message)
        return WebhookResponse(
            status="duplicate" if result.duplicate else "processed",
            messageId=message.message_id,
            state=result.state,
            reply=result.reply,
        )

    @app.get("/conversations/{phone}")
    async def get_conversation(phone: Phone, request: Request) -> ConversationResponse:
        conversation = request.app.state.bot.get_conversation(phone)
        if conversation is None:
            raise HTTPException(status_code=404, detail="No existe conversación")
        return ConversationResponse(
            phone=phone,
            state=conversation.state,
            lastMessageAt=conversation.last_message_at,
        )

    return app


app = create_app()
