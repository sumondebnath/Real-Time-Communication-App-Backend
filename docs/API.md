# Real-Time Communication Backend — API & Protocol Contract

This is the contract the React frontend should be built against.

**All REST URLs end with a trailing slash (`/`).** A missing slash on a `POST` causes a 500 in `DEBUG` mode because Django's `APPEND_SLASH` cannot safely redirect a POST. Always include the trailing slash.

Base URL: `http://localhost:8000` (local dev). All REST requests/responses are JSON.

## Running locally

- Copy `.env.example` to `.env` and set values as needed; with `DEBUG=True` the app supplies a dev-only `SECRET_KEY` and `CORS_ALLOWED_ORIGINS=http://localhost:5173` by default.
- Apply migrations: `python manage.py migrate`.
- Serve via ASGI: `daphne -b 0.0.0.0 -p 8000 config.asgi:application`. `manage.py runserver` uses the WSGI handler in Django 6.1 and will **not** accept WebSocket connections.
- Run tests: `pytest -v`.

## Authentication

- Most endpoints require a JWT access token: `Authorization: Bearer <access>`.
- Access token lifetime: 15 minutes; refresh token lifetime: 7 days.
- Refresh token rotation and blacklisting are enabled (`ROTATE_REFRESH_TOKENS`, `BLACKLIST_AFTER_ROTATION`).
- Default DRF throttles apply (`anon`: 60/min, `user`: 240/min) in addition to scoped throttles listed below; any endpoint may return `429 Too Many Requests` with `{"detail": "Request was throttled. Expected available in X seconds."}`.

## REST endpoints

### Auth (`/api/auth/`)

| Method & path | Auth | Request body | Success | Errors |
|---|---|---|---|---|
| `POST /api/auth/register/` | No | `{"username": str, "email": str, "password": str}` (`email` required, unique case-insensitive and stored lowercase; `password` must pass Django validators) | `201` `{"id": int, "username": str, "email": str}` | `400` validation errors (duplicate email `{"email": [...]}`, weak password `{"password": [...]}`), `429` (`auth` scope: 20/min) |
| `POST /api/auth/login/` | No | `{"username": str, "password": str}` | `200` `{"access": str, "refresh": str}` | `401` invalid credentials, `429` (`auth` scope: 20/min) |
| `POST /api/auth/refresh/` | No | `{"refresh": str}` | `200` `{"access": str, "refresh": str}` (new refresh token; old one is blacklisted) | `400` missing field, `401` invalid/expired/blacklisted refresh, `429` |
| `POST /api/auth/logout/` | Yes | `{"refresh": str}` | `204` (no body); blacklists the refresh token | `400` `{"detail": "Invalid refresh token."}` (missing/garbage token), `401` missing/invalid access token, `429` |
| `GET /api/auth/me/` | Yes | — | `200` `{"id": int, "username": str, "email": str}` | `401`, `429` |

### Rooms (`/api/rooms/`)

| Method & path | Auth | Request body | Success | Errors |
|---|---|---|---|---|
| `POST /api/rooms/` | Yes | Optional: `{"name": str (max 100), "passcode": str (max 64)}` | `201` `{"code": str, "name": str, "host": str, "has_passcode": bool, "is_active": bool, "participant_count": int, "created_at": iso-str}` (`host` is username; `participant_count` counts active participants) | `400` validation, `401`, `429` (`room_create` scope: 20/hour, or max 10 active rooms per host with `{"detail": "Too many active rooms. End one first."}`) |
| `GET /api/rooms/ice-servers/` | Yes | — | `200` `{"iceServers": [{"urls": "stun:stun.l.google.com:19302"}]}`; appends a TURN entry with `username` and `credential` when `TURN_URLS` and `TURN_USERNAME` are configured | `401`, `429` |
| `GET /api/rooms/<code>/` | Yes | — | `200`. **Host:** all fields from create (`code`, `name`, `host`, `has_passcode`, `is_active`, `participant_count`, `created_at`). **Non-host:** only `{"code": str, "has_passcode": bool, "is_active": bool}` (no room name, host username, participant count, or creation time). | `401`, `404` unknown or inactive room, `429` |
| `POST /api/rooms/<code>/ticket/` | Yes | `{"passcode": str}` required only for non-hosts when `room.has_passcode` is true | `200` `{"ticket": str}` — short-lived signed ticket (60s TTL) bound to user **and** room | `401`, `403` `{"detail": "Invalid passcode."}` for guests, `404` unknown or inactive room, `429` (`ticket` scope: 30/min) |
| `POST /api/rooms/<code>/end/` | Yes (host only) | — | `204` (no body); marks room inactive, closes all open participant rows, sends `room.closed` to connected sockets | `401`, `403` `{"detail": "Only the host can end the meeting."}`, `404` unknown or already-ended room, `429` |

## Ticket & WebSocket connection flow

1. Client registers/logs in via REST and stores the JWT access + refresh tokens.
2. (Optional) Client calls `GET /api/rooms/<code>/` to learn `has_passcode` and decide whether to prompt for a passcode.
3. Client calls `POST /api/rooms/<code>/ticket/` with `Authorization: Bearer <access>` (and `passcode` for a passcode-protected room if not the host). The browser WebSocket API cannot send `Authorization` headers, hence the ticket.
4. Client opens `ws(s)://<host>/ws/rooms/<code>/?ticket=<ticket>` (`code`: `[A-Za-z0-9_-]{4,40}`). The browser must send an `Origin` header matching `CORS_ALLOWED_ORIGINS`; connections with a missing or disallowed Origin are rejected before reaching the consumer.
5. `TicketAuthMiddleware` validates the signed ticket (60s max age, user ID + room code) and sets `scope["user"]` and `scope["ticket_room"]`. The consumer **accepts the socket first**, then closes with a custom code on failure so the browser can read it (closing before accept appears as a generic 1006).

## WebSocket message protocol

All messages are JSON text frames, max **64 KB** (`MAX_MESSAGE_CHARS`). Binary frames are closed with `1003`; empty frames, invalid JSON, non-object JSON, unknown `type`, invalid `to`, and frames received before joining are ignored; oversized frames are closed with `1009`.

### Server -> client

| Message | Shape | Notes |
|---|---|---|
| `welcome` | `{"type": "welcome", "peer_id": "<32 lowercase hex>"}` | Sent once on successful join. Save this `peer_id`; other peers address you with it. |
| `peer-joined` / `peer-left` | `{"type": "peer-joined", "from": "<peer_id>", "user": {"id": int, "name": str}, "data": null}` | Broadcast to room; never echoed to the actor. |
| Relayed signaling / app messages | `{"type": "<offer\|answer\|ice-candidate\|chat\|draw\|clear-board\|media-state>", "from": "<peer_id>", "user": {"id": int, "name": str}, "data": <unchanged>}` | Server never inspects `data`; never echoes to sender. |
| `pong` | `{"type": "pong"}` | Reply to `ping`; never relayed. |
| `meeting-ended` | `{"type": "meeting-ended", "from": null, "user": null, "data": null}` | Sent on `POST /api/rooms/<code>/end/`, immediately followed by close `4000`. |

### Client -> server

| Message | Shape | Routing |
|---|---|---|
| `ping` | `{"type": "ping"}` | **Required every 30 seconds after `welcome`.** Refreshes `Participant.last_seen` (90s TTL); server replies `{"type": "pong"}` and never relays it. Without pings, the participant is treated as inactive and no longer counts toward room capacity. |
| `offer`, `answer`, `ice-candidate` | `{"type": "offer", "to": "<target 32-hex peer_id>", "data": <SDP/ICE payload>}` | Sent **only** to the target peer within the same room; invalid `to` is ignored. |
| `chat`, `draw`, `clear-board`, `media-state` | `{"type": "chat", "data": <payload>}` | Broadcast to everyone in the room **except** the sender (`to` ignored). |

Maximum active participants per room: **6** (mesh topology limit). Active = `left_at IS NULL` and `last_seen` within the last 90 seconds.

## WebSocket close codes

| Code | Meaning |
|---|---|
| `4401` | Unauthenticated: missing, invalid, expired, or malformed ticket, or inactive user. |
| `4403` | Forbidden: ticket room does not match the URL room. |
| `4404` | Not found: room does not exist or is inactive/ended. |
| `4409` | Room full (6 active participants). |
| `4000` | Meeting ended by host (`meeting-ended` sent first). |
| `1003` | Binary frame unsupported. |
| `1009` | Message too big (> 64 KB). |
| `1000` | Normal close (including Origin denial before the consumer). |
