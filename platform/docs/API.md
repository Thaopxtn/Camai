# API summary

All public endpoints are under `/api/v1` and require the same-origin authenticated session unless noted.

| Area | Endpoints |
|---|---|
| Authentication | `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me`, `GET /auth/verify` |
| Live/infrastructure | `GET /overview`, `GET/POST /nvrs`, `POST /nvrs/{id}/probe`, `POST /nvrs/{id}/discover`, `GET/POST /cameras` |
| Events | `GET /events`, `POST /events/{id}/playback`, `GET /snapshots/{id}` |
| Watchlists | `GET/POST /watchlists` |
| AI | `GET /ai-models`; internal `GET /ingest/cameras`, `POST /ingest/events` |
| Realtime | WebSocket `/ws/events` |

Mutating browser requests require `X-CSRF-Token`. AI ingest uses `X-CamAI-Token` on the private network. Production disables interactive OpenAPI documentation by default.
