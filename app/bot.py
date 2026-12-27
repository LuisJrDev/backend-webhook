import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.external_api import CustomerApi, CustomerNotFound, ExternalApiError, Product
from app.logs import mask_phone
from app.schemas import IncomingMessage
from app.states import State

logger = logging.getLogger("webhook")

MENU_TEXT = "Elige una opción:\n1) Mis productos\n2) Asesor"


@dataclass
class Conversation:
    state: State = State.INICIO
    last_message_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    processed_ids: set[str] = field(default_factory=set)
    # Los mensajes de un mismo cliente se procesan de a uno; así, dos copias que
    # llegan al mismo tiempo no se ejecutan dos veces
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass(frozen=True)
class Result:
    state: State
    reply: str | None
    duplicate: bool = False


class Bot:
    def __init__(self, api: CustomerApi):
        self._api = api
        # En memoria: se pierde al reiniciar. En producción iría en una base de datos.
        self._conversations: dict[str, Conversation] = {}

    def get_conversation(self, phone: str) -> Conversation | None:
        return self._conversations.get(phone)

    async def handle(self, message: IncomingMessage) -> Result:
        received_at = datetime.now(timezone.utc)
        phone = mask_phone(message.phone)
        conversation = self._conversations.setdefault(message.phone, Conversation())

        async with conversation.lock:
            if message.message_id in conversation.processed_ids:
                logger.info("Mensaje repetido messageId=%r from=%s", message.message_id, phone)
                return Result(conversation.state, reply=None, duplicate=True)

            previous = conversation.state
            try:
                reply, new_state = await self._next_step(previous, message)
            except Exception as error:
                # No se marca como procesado, así un reintento puede funcionar
                logger.error(
                    "Error inesperado messageId=%r from=%s error=%s",
                    message.message_id, phone, type(error).__name__,
                )
                raise

            conversation.state = new_state
            conversation.last_message_at = received_at
            conversation.processed_ids.add(message.message_id)
            logger.info(
                "Mensaje procesado messageId=%r from=%s estado=%s->%s",
                message.message_id, phone, previous, new_state,
            )
            return Result(new_state, reply)

    async def _next_step(self, state: State, message: IncomingMessage) -> tuple[str, State]:
        """Tabla de transiciones: devuelve la respuesta del bot y el siguiente estado."""
        text = message.text or ""

        if state == State.INICIO:
            greeting = f"¡Hola, {message.name}!" if message.name else "¡Hola!"
            return f"{greeting} {MENU_TEXT}", State.MENU

        if state == State.MENU:
            if text == "1":
                return "Escribe tu número de cliente.", State.ESPERANDO_ID
            if text == "2":
                return "Te estamos transfiriendo a un asesor.", State.INICIO
            return f"Opción no válida. {MENU_TEXT}", State.MENU

        if not re.fullmatch(r"[0-9]{1,18}", text):
            return (
                "El número de cliente debe tener solo números, por ejemplo: 15.",
                State.ESPERANDO_ID,
            )
        return await self._customer_products(int(text), message)

    async def _customer_products(
        self, customer_id: int, message: IncomingMessage
    ) -> tuple[str, State]:
        try:
            products = await self._api.get_products(customer_id)
        except CustomerNotFound:
            return (
                "Cliente no encontrado. Escribe de nuevo tu número de cliente.",
                State.ESPERANDO_ID,
            )
        except ExternalApiError as error:
            logger.error(
                "Falla de la API externa messageId=%r from=%s error=%s",
                message.message_id, mask_phone(message.phone), error,
            )
            return (
                "Disculpa, no pudimos consultar tus productos. "
                f"Intenta más tarde.\n\n{MENU_TEXT}",
                State.MENU,
            )

        if not products:
            return f"No tienes productos.\n\n{MENU_TEXT}", State.MENU
        return f"{format_products(products)}\n\n{MENU_TEXT}", State.MENU


def format_products(products: list[Product]) -> str:
    lines = [
        f"- {p.name}: ${p.price:,.2f} x {p.quantity} = ${p.subtotal:,.2f}" for p in products
    ]
    total = sum(p.subtotal for p in products)
    return "\n".join(["Tus productos:", *lines, f"Total: ${total:,.2f}"])
