#!/usr/bin/env bash
set -euo pipefail

if ! command -v docker >/dev/null 2>&1; then
  echo "Install Docker Engine from https://docs.docker.com/engine/install/ before continuing." >&2
  exit 1
fi
docker compose version >/dev/null
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
platform_root="$(cd "$script_dir/.." && pwd)"
if [[ ! -f "$platform_root/../.env" ]]; then
  cp "$platform_root/../.env.example" "$platform_root/../.env"
  echo "Edit $platform_root/../.env and configure the NVR before starting." >&2
  exit 1
fi
if [[ ! -f "$platform_root/.env" ]]; then
  cp "$platform_root/.env.example" "$platform_root/.env"
  echo "Edit $platform_root/.env and replace every placeholder before starting." >&2
  exit 1
fi
docker compose --env-file "$platform_root/../.env" --env-file "$platform_root/.env" -f "$platform_root/compose.yaml" config --quiet
echo "Configuration is valid. Start with: docker compose --env-file '$platform_root/../.env' --env-file '$platform_root/.env' -f '$platform_root/compose.yaml' --profile ai up -d --build"
