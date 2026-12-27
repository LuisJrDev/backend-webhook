import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.states import State


def normalize_phone(value: str) -> str:
    """Deja solo los dígitos, para que "+57300..." y "57300..." sean el mismo cliente."""
    phone = value.strip().removeprefix("+")
    if not re.fullmatch(r"[0-9]{7,15}", phone):
        raise ValueError("teléfono inválido")
    return phone


Phone = Annotated[str, AfterValidator(normalize_phone)]


class IncomingMessage(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, coerce_numbers_to_str=True)

    phone: Phone = Field(alias="from")
    message_id: str = Field(alias="messageId", min_length=1)
    name: str | None = None
    text: str | None = None


class WebhookResponse(BaseModel):
    status: Literal["processed", "duplicate"]
    messageId: str
    state: State
    reply: str | None  # None si el mensaje es repetido: no hay nada nuevo que enviar


class ConversationResponse(BaseModel):
    phone: str
    state: State
    lastMessageAt: datetime
