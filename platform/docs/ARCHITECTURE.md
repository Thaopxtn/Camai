# CamAI V2 architecture

```mermaid
flowchart LR
  NVR["NVR / IP camera"] -->|RTSP / ONVIF| G["go2rtc"]
  G -->|WebRTC primary| GW["Authenticated nginx gateway"]
  G -->|MSE / HLS fallback| GW
  GW --> WEB["Next.js console"]
  G -->|RTSP inside Docker network| AI["Per-camera AI workers"]
  AI -->|signed event ingest| API["FastAPI + RBAC"]
  API --> PG[(PostgreSQL)]
  API --> R[(Redis)]
  API --> MQ[(RabbitMQ)]
  API -->|WebSocket| WEB
  API -->|playback registration| G
  API --> OBS["Prometheus / Loki / Tempo / Sentry"]
```

## Trust boundaries

- The browser only sees `/go2rtc/*` after nginx `auth_request`; it never receives RTSP credentials.
- NVR credentials are encrypted at rest with Fernet and are only decrypted by the API/stream-control path.
- AI workers ingest events with a separate internal token and cannot administer users or NVRs.
- All public identifiers are UUIDs. PostgreSQL queries use SQLAlchemy parameters and tenant-ready ownership columns.

## AI pipeline

`RTSP -> bounded frame queue -> vehicle/person detector -> tracker -> plate/helmet detector -> perspective correction -> PaddleOCR/PP-OCR -> Vietnamese validation -> event deduplication -> database + WebSocket`

Each camera runs independently and reconnects with exponential backoff. Queues drop stale frames under load so latency stays bounded instead of accumulating minutes of delay.
