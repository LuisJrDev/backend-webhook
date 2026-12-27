# Webhook de conversación

Bot que recibe mensajes por webhook, lleva el estado de cada cliente y consulta sus
productos en [dummyjson.com](https://dummyjson.com).

## Ejecutar

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn main:app --reload
```

Documentación interactiva: http://localhost:8000/docs

## Pruebas

```bash
.venv/bin/python -m unittest
```

No usan internet: la API externa está simulada.

## Endpoints

| Método y ruta | Recibe | Responde |
|---|---|---|
| `POST /webhook` | `from` y `messageId` (obligatorios), `name`, `text` | 200 procesado o repetido, 400 datos faltantes o inválidos, 500 error interno |
| `GET /conversations/{phone}` | Teléfono del cliente | 200 estado y fecha del último mensaje, 400 teléfono inválido, 404 no existe conversación, 500 error interno |

```bash
curl -X POST localhost:8000/webhook -H 'Content-Type: application/json' \
  -d '{"from": "573001234567", "messageId": "m1", "name": "Ana", "text": "hola"}'
```

La respuesta del bot viene en el campo `reply`. En un mensaje repetido, `status` es
`duplicate` y `reply` es `null`.

## Decisiones

- **Estado en memoria:** se pierde al reiniciar y exige un solo proceso (sin `--workers`).
  En producción iría en una base de datos.
- **Repetidos:** se identifican por teléfono + `messageId`. Los mensajes de un mismo
  cliente se procesan de a uno, así que dos copias simultáneas se ejecutan una sola vez.
- **Total:** suma de precio × cantidad, sin los descuentos que también devuelve la API.
- **API externa:** primero `/users/{id}` y luego `/carts/user/{id}`, con timeout de 5 s.
  Si falla, el bot se disculpa y vuelve al menú; el webhook responde 200 igualmente.
- **Logs:** el teléfono sale enmascarado (`57300****567`), también en el log de acceso de
  uvicorn. No se registran el nombre, el texto del mensaje ni el número de cliente.
