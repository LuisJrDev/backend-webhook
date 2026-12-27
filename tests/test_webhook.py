import asyncio
import logging
import unittest

import httpx
from fastapi.testclient import TestClient

from app.bot import Bot
from app.external_api import BASE_URL, CustomerApi
from app.logs import MaskPhonesInAccessLog, mask_phone
from app.schemas import IncomingMessage
from main import create_app

PHONE = "573001234567"
CART = {"carts": [{"products": [
    {"title": "Lápiz", "price": 0.1, "quantity": 3, "discountedTotal": 0.2},
    {"title": "Reloj", "price": 1000.5, "quantity": 2, "discountedTotal": 1500},
]}]}


class FakeApi:
    """1: con productos, 2: carrito vacío, 3: no responde, 4: error 500,
    5: respuesta que no es JSON, 6: falla solo el carrito, otro: 404."""

    def __init__(self):
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        customer = path.rsplit("/", 1)[-1]
        if customer == "3":
            raise httpx.ReadTimeout("timeout", request=request)
        if customer == "4" or path == "/carts/user/6":
            return httpx.Response(500)
        if customer == "5":
            return httpx.Response(200, text="<html>")
        if customer not in {"1", "2", "6"}:
            return httpx.Response(404, json={"message": "not found"})
        if path.startswith("/users/"):
            return httpx.Response(200, json={"id": int(customer)})
        return httpx.Response(200, json=CART if customer == "1" else {"carts": []})


class WebhookTest(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        client = TestClient(
            create_app(httpx.MockTransport(self.api)), raise_server_exceptions=False
        )
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.counter = 0

    def send(self, text, phone=PHONE, message_id=None):
        self.counter += 1
        response = self.client.post("/webhook", json={
            "from": phone, "messageId": message_id or f"m{self.counter}",
            "name": "Ana", "text": text,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def ask_products(self, customer_id):
        self.send("hola")
        self.send("1")
        return self.send(customer_id)

    # 1. Validación
    def test_rejects_missing_required_fields(self):
        valid = {"from": PHONE, "messageId": "m1", "text": "hola"}
        for field in ("from", "messageId"):
            for bad in ({k: v for k, v in valid.items() if k != field},
                        valid | {field: ""}, valid | {field: "  "}, valid | {field: None}):
                with self.subTest(field=field, body=bad):
                    response = self.client.post("/webhook", json=bad)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json()["detail"])
        self.assertEqual(self.client.get(f"/conversations/{PHONE}").status_code, 404)

    def test_rejects_invalid_json(self):
        response = self.client.post(
            "/webhook", content="{", headers={"content-type": "application/json"})
        self.assertEqual(response.status_code, 400)

    # 2. Flujo
    def test_greets_by_name_and_shows_menu(self):
        body = self.send("cualquier cosa")
        self.assertEqual(body["state"], "MENU")
        for expected in ("Ana", "1) Mis productos", "2) Asesor"):
            self.assertIn(expected, body["reply"])

    def test_menu_options(self):
        self.send("hola")
        invalid = self.send("9")
        self.assertEqual(invalid["state"], "MENU")
        self.assertIn("Opción no válida", invalid["reply"])
        self.assertIn("1) Mis productos", invalid["reply"])
        self.assertEqual(self.send("2")["state"], "INICIO")
        self.assertEqual(self.send("hola")["state"], "MENU")
        self.assertEqual(self.send("1")["state"], "ESPERANDO_ID")

    def test_non_numeric_id_does_not_call_api(self):
        for text in ("abc", "1a", "-1", "1.5", "²", "", "9" * 5000):
            with self.subTest(text=text[:10]):
                self.setUp()
                body = self.ask_products(text)
                self.assertEqual(body["state"], "ESPERANDO_ID")
                self.assertIn("solo números", body["reply"])
                self.assertEqual(self.api.calls, [])

    def test_customers_do_not_share_state(self):
        self.ask_products("abc")
        self.assertEqual(self.send("hola", phone="573009999999")["state"], "MENU")
        self.assertEqual(
            self.client.get(f"/conversations/{PHONE}").json()["state"], "ESPERANDO_ID")

    # 3. API externa
    def test_products_and_total(self):
        body = self.ask_products("1")
        self.assertEqual(body["state"], "MENU")
        self.assertIn("Lápiz: $0.10 x 3 = $0.30", body["reply"])
        self.assertIn("Total: $2,001.30", body["reply"])
        self.assertIn("1) Mis productos", body["reply"])
        self.assertEqual(self.api.calls, ["/users/1", "/carts/user/1"])

    def test_empty_cart(self):
        body = self.ask_products("2")
        self.assertEqual(body["state"], "MENU")
        self.assertIn("No tienes productos", body["reply"])

    def test_unknown_customer_can_retry(self):
        body = self.ask_products("999")
        self.assertEqual(body["state"], "ESPERANDO_ID")
        self.assertIn("Cliente no encontrado", body["reply"])
        self.assertEqual(self.api.calls, ["/users/999"])
        self.assertIn("Total", self.send("1")["reply"])

    def test_api_failures_return_to_menu(self):
        for customer in ("3", "4", "5", "6"):
            with self.subTest(customer=customer):
                self.setUp()
                body = self.ask_products(customer)
                self.assertEqual(body["state"], "MENU")
                self.assertIn("Disculpa", body["reply"])
                self.assertIn("1) Mis productos", body["reply"])

    # 4. Repetidos
    def test_duplicate_does_not_advance(self):
        self.send("hola", message_id="a")
        self.send("1", message_id="b")
        before = self.client.get(f"/conversations/{PHONE}").json()
        body = self.send("1", message_id="b")
        self.assertEqual((body["status"], body["reply"]), ("duplicate", None))
        self.assertEqual(self.client.get(f"/conversations/{PHONE}").json(), before)

    def test_same_message_id_from_other_phone_is_processed(self):
        self.send("hola", message_id="a")
        body = self.send("hola", phone="573009999999", message_id="a")
        self.assertEqual(body["status"], "processed")

    def test_simultaneous_duplicates_run_once(self):
        async def scenario():
            calls = []

            async def slow(request):
                calls.append(request.url.path)
                await asyncio.sleep(0.02)
                return httpx.Response(200, json={"carts": []})

            async with httpx.AsyncClient(
                base_url=BASE_URL, transport=httpx.MockTransport(slow)
            ) as client:
                bot = Bot(CustomerApi(client))

                def message(message_id, text):
                    return IncomingMessage.model_validate(
                        {"from": PHONE, "messageId": message_id, "text": text})

                await bot.handle(message("a", "hola"))
                await bot.handle(message("b", "1"))
                results = await asyncio.gather(
                    *(bot.handle(message("c", "7")) for _ in range(5)))
            return calls, results

        calls, results = asyncio.run(scenario())
        self.assertEqual(calls, ["/users/7", "/carts/user/7"])
        self.assertEqual(sum(not r.duplicate for r in results), 1)

    def test_unexpected_error_returns_500_and_allows_retry(self):
        self.send("hola")
        self.send("1")
        bot = self.client.app.state.bot
        original = bot._api.get_products

        async def broken(customer_id):
            raise RuntimeError

        bot._api.get_products = broken
        payload = {"from": PHONE, "messageId": "x", "text": "1"}
        self.assertEqual(self.client.post("/webhook", json=payload).status_code, 500)
        bot._api.get_products = original
        self.assertEqual(self.send("1", message_id="x")["status"], "processed")

    # 5. Consulta del estado
    def test_conversation_status(self):
        self.send("hola")
        response = self.client.get(f"/conversations/{PHONE}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "MENU")
        self.assertIn("lastMessageAt", response.json())
        self.assertEqual(self.client.get(f"/conversations/+{PHONE}").status_code, 200)
        self.assertEqual(self.client.get("/conversations/573000000000").status_code, 404)
        self.assertEqual(self.client.get("/conversations/abc").status_code, 400)

    # 6. Logs
    def test_logs_mask_phone(self):
        self.assertEqual(mask_phone(PHONE), "57300****567")
        with self.assertLogs("webhook", "INFO") as logs:
            self.ask_products("3")
        output = "\n".join(logs.output)
        self.assertIn("57300****567", output)
        self.assertIn("MENU->ESPERANDO_ID", output)
        self.assertNotIn(PHONE, output)

    def test_access_log_masks_phone(self):
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5000", "GET", f"/conversations/{PHONE}", "1.1", 200), None)
        MaskPhonesInAccessLog().filter(record)
        self.assertIn("/conversations/57300****567", record.getMessage())


if __name__ == "__main__":
    unittest.main()
