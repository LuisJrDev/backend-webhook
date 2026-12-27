import logging
import re


def mask_phone(phone: str) -> str:
    """573001234567 -> 57300****567"""
    if len(phone) <= 8:
        return "*" * len(phone)
    return phone[:5] + "*" * (len(phone) - 8) + phone[-3:]


class MaskPhonesInAccessLog(logging.Filter):
    """uvicorn registra la ruta completa, y /conversations/{phone} lleva el teléfono."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"[0-9]{7,}", lambda m: mask_phone(m.group()), arg)
                if isinstance(arg, str)
                else arg
                for arg in record.args
            )
        return True


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s"
    )
    # httpx registra cada URL consultada, que incluye el ID del cliente
    logging.getLogger("httpx").setLevel(logging.WARNING)

    access_log = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, MaskPhonesInAccessLog) for f in access_log.filters):
        access_log.addFilter(MaskPhonesInAccessLog())
