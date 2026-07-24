# Security model

## Trust boundaries

The browser talks only to the same-origin gateway. NVR credentials and RTSP URLs stay in the API/go2rtc network. Access tokens and refresh tokens use `HttpOnly` cookies; state-changing requests also require the double-submit CSRF token and an allowed origin.

## Implemented controls

- Argon2 password hashing; short-lived JWT access tokens; rotating, hashed refresh tokens.
- RBAC permissions for live view, events, exports, watchlists, infrastructure, AI, users and audit.
- Fernet encryption for NVR usernames, passwords and stored source URIs.
- Strict Pydantic input models, bounded search parameters and parameterized SQLAlchemy queries.
- Trusted-host, CORS, CSP nonce, security headers, no browser-side secret storage and audit records for privileged actions.
- Internal AI ingest token with constant-time comparison; go2rtc API not published directly.

## Deployment obligations

- Terminate TLS, use `Secure` cookies and rotate all generated secrets before production.
- Segment the NVR network and restrict API egress to approved recorder addresses; channel discovery is an administrator-only outbound request.
- Enable 2FA/SSO before Internet exposure. The schema reserves 2FA state; an identity provider integration is still required.
- Define retention, lawful basis and access policy before enabling face recognition or cross-camera biometric search.
- Run a threat model and penetration test after adding custom models, vendor SDKs or public ingress.
