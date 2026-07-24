# Operations runbook

## Health and logs

```powershell
docker compose -f platform\compose.yaml ps
docker compose -f platform\compose.yaml logs -f api web go2rtc ai-worker
Invoke-RestMethod http://127.0.0.1:8090/api/v1/health
```

Metrics are exposed internally at `/metrics`. The monitoring profile provisions Prometheus, Grafana, Loki and Tempo data sources.

## Common incidents

- Black browser video with working RTSP: inspect WebRTC candidate/NAT, browser codec support, then MSE/HLS fallback and go2rtc logs.
- AI offline: verify the selected artifact exists, its license permits deployment, the worker can open `rtsp://go2rtc:8554/<stream>`, and device/runtime match.
- OCR drift: keep scene and plate crops for an approved validation set, review confidence distributions, and roll back the model registry entry if quality drops.
- NVR discovery fails: verify HTTP port, vendor, Digest credentials and recorder network access. Live RTSP and HTTP discovery use different ports.
- Docker commands hang: check Docker Desktop/WSL health and disk space before restarting Docker. Restarting Docker can interrupt every local container, so coordinate it first.

## Backup and restore

Back up PostgreSQL with `pg_dump`, the encrypted secret key from the secret manager, configuration, model manifests and the event snapshot volume. Do not treat Redis or RabbitMQ as the authoritative event store.
