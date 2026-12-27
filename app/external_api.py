from dataclasses import dataclass
from decimal import Decimal

import httpx

BASE_URL = "https://dummyjson.com"
TIMEOUT_SECONDS = 5.0


class CustomerNotFound(Exception):
    """La API respondió 404: el cliente no existe."""


class ExternalApiError(Exception):
    """La API falló, no respondió a tiempo o devolvió algo inesperado."""


@dataclass(frozen=True)
class Product:
    name: str
    price: Decimal
    quantity: int

    @property
    def subtotal(self) -> Decimal:
        return self.price * self.quantity


class CustomerApi:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def get_products(self, customer_id: int) -> list[Product]:
        """Valida que el cliente exista y después trae los productos de su carrito."""
        await self._get(f"/users/{customer_id}")
        data = await self._get(f"/carts/user/{customer_id}")
        try:
            return [
                Product(item["title"], Decimal(item["price"]), int(item["quantity"]))
                for cart in data["carts"]
                for item in cart["products"]
            ]
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise ExternalApiError("formato inesperado") from error

    async def _get(self, path: str) -> dict:
        try:
            response = await self._client.get(path)
            if response.status_code == 404:
                raise CustomerNotFound
            response.raise_for_status()
            # Decimal evita errores de redondeo al sumar dinero
            return response.json(parse_float=Decimal)
        except (httpx.HTTPError, ValueError) as error:
            # Solo el tipo de error: el mensaje de httpx incluye la URL con el ID del cliente
            raise ExternalApiError(type(error).__name__) from error
