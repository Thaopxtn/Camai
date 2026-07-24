# CamAI engineering rules

- Keep the existing root MVP operational. New commercial-platform work lives under `platform/` until a migration is explicitly approved.
- Never commit NVR credentials, JWT keys, encryption keys, database passwords, biometric images, or production `.env` files.
- Browser clients never receive RTSP URLs or NVR passwords. Live and playback video must pass through go2rtc and the authenticated gateway.
- Use UUID public identifiers, Pydantic request schemas with unknown fields rejected, SQLAlchemy parameterized queries, and server-side RBAC.
- Keep camera workers isolated. A failed stream must reconnect with backoff without stopping other cameras.
- OpenCV frames are BGR and indexed `[y, x]`; release every capture/decoder in `finally`.
- Do not claim plate, helmet, face, or re-identification accuracy without a versioned dataset and benchmark report.
- Ultralytics code/models require AGPL-3.0 compliance or a commercial Ultralytics license for proprietary deployment.
- Run API tests, AI unit tests, frontend type checks, and a production frontend build before handoff.
