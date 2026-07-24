# CamAI V2

Commercial-style VMS/ANPR platform built beside the working root MVP. It adds authenticated multi-camera WebRTC, PostgreSQL metadata, RBAC, watchlists, intelligent search, independent AI camera workers and an observability profile.

## Quick start on Windows

```powershell
cd D:\luufilelaptrinh\CamAI\platform
.\scripts\install.ps1
# Set BOOTSTRAP_ADMIN_PASSWORD in .env to a password you know.
.\scripts\start.ps1
```

Open `http://127.0.0.1:8090`. Add `-WithAI` after placing licensed plate/helmet artifacts under `platform/models/`. Add `-WithMonitoring` for Prometheus, Grafana, Loki and Tempo.

The root MVP remains available at `http://127.0.0.1:8080` and is not modified by V2 startup.

Documentation: [architecture](docs/ARCHITECTURE.md), [PDF feature matrix](docs/FEATURE_MATRIX.md), [deployment](docs/DEPLOYMENT.md), [security](docs/SECURITY.md), [operations](docs/OPERATIONS.md), [capacity](docs/CAPACITY.md), [API](docs/API.md) and [licensing](docs/LICENSING.md).

## AI model policy

YOLO11 n/s/m/l/x choices are registered. Generic pretrained detection weights do not detect Vietnamese plates or helmets. Configure `AI_PLATE_MODEL` and optional helmet weights with artifacts whose license permits your deployment. See [FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md) and [LICENSING.md](docs/LICENSING.md).

## Developer checks

```powershell
python -m pytest services\api\tests
python -m pytest services\ai\tests
pnpm --dir apps\web install
pnpm --dir apps\web typecheck
pnpm --dir apps\web build
docker compose config --quiet
```
