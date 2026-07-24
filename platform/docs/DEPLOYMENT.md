# Deployment

## Windows workstation

1. Install Docker Desktop with WSL2 and reserve enough disk space for model and database volumes.
2. Run `platform\scripts\install.ps1` once. It creates `platform\.env` with cryptographically random secrets.
3. Review `NVR_*` and `CAMAI_WEBRTC_CANDIDATE` in the root `.env`; review the bootstrap email/password, service secrets and model paths in `platform\.env`.
4. Run `platform\scripts\start.ps1`. Add `-WithAI` for licensed inference weights and `-WithMonitoring` for the observability stack.
5. Open `http://127.0.0.1:8090`, sign in, rotate the bootstrap password, then import only the required NVR channels.

## Ubuntu server

Run `platform/scripts/install-ubuntu.sh`, review `.env`, then use Docker Compose with the same profiles. Put TLS termination in front of the gateway and set `SESSION_COOKIE_SECURE=true`, the public origin and the WebRTC candidate.

## Production rules

- Bind PostgreSQL, Redis, RabbitMQ and the go2rtc HTTP API only to the private Compose network.
- Expose the gateway through HTTPS; expose only the configured WebRTC TCP/UDP media port.
- Back up PostgreSQL and the event snapshot volume independently. The NVR remains the video system of record.
- Mount licensed models read-only and record their version, checksum, dataset scope and approval status.
- Use an external secret manager instead of committing `.env`.
