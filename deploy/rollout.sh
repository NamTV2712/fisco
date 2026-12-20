#!/usr/bin/env bash
# Run from the pilot root with its own Compose project and environment.
set -euo pipefail
candidate=${1:?Provide an immutable image reference}
compose=(docker compose -f deploy/docker-compose.yml)
export FISCO_PILOT_IMAGE="$candidate"

# Only the CI runner accepts a locally built image. Servers pull by digest.
if [[ "$candidate" =~ ^ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+@sha256:[a-f0-9]{64}$ ]]; then
  docker pull "$candidate"
elif [[ "${GITHUB_ACTIONS:-}" != true || ! "$candidate" =~ ^fisco-pilot:[a-f0-9]{40}$ ]]; then
  echo "Expected a GHCR image pinned by digest" >&2
  exit 2
fi

"${compose[@]}" config --quiet
current=$("${compose[@]}" ps -q api)
previous=""
if [[ -n "$current" ]]; then
  previous=$(docker inspect -f '{{.Config.Image}}' "$current")
  # Preserve the running image even when migrating from a mutable local tag.
  if [[ ! "$previous" =~ @sha256:[a-f0-9]{64}$ ]]; then
    image_id=$(docker inspect -f '{{.Image}}' "$current")
    previous="fisco-pilot:rollback-${image_id#sha256:}"
    docker tag "$image_id" "$previous"
  fi
fi

activate() {
  export FISCO_PILOT_IMAGE="$1"
  "${compose[@]}" up -d --no-build --wait --wait-timeout 150 api edgar-worker || return 1
  "${compose[@]}" exec -T api .venv/bin/python - <<'PY' || return 1
import json
from urllib.request import urlopen

for path in ("/health/ready", "/", "/pilot/pilot.js"):
    with urlopen("http://127.0.0.1:8765" + path, timeout=5) as response:
        if response.status != 200 or not (body := response.read()):
            raise SystemExit("Empty or unsuccessful response from " + path)
        if path == "/health/ready" and json.loads(body).get("status") != "ready":
            raise SystemExit("Database readiness check failed")
PY
  sleep 5
  local worker
  worker=$("${compose[@]}" ps -q edgar-worker) || return 1
  [[ -n "$worker" && "$(docker inspect -f '{{.State.Running}}:{{.RestartCount}}' "$worker")" == true:0 ]]
}

if activate "$candidate"; then
  echo "Pilot healthy on $candidate"
  exit 0
fi
echo "Pilot rollout failed" >&2
if [[ -n "$previous" && "$previous" != "$candidate" ]]; then
  echo "Restoring $previous" >&2
  if activate "$previous"; then
    echo "Previous pilot restored" >&2
  else
    echo "Rollback failed. Operator intervention required." >&2
  fi
else
  echo "No distinct prior release is available to restore." >&2
fi
exit 1
