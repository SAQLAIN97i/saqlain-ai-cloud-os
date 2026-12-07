#!/usr/bin/env bash
# Wait asynchronously for the Docker-in-Docker daemon. Codespaces can invoke
# postStartCommand before dockerd is ready; do not silently skip MausBot startup.
set -u
cd "$(dirname "$0")/.."

log_file="logs/codespaces-start.log"
mkdir -p logs

# A kernel-managed lock is released automatically when the process exits or
# the Codespace stops; unlike a persisted PID file, it cannot become stale.
exec 9>"logs/.codespaces-start.lock"
if ! flock -n 9; then
  echo "MausBot startup supervisor is already active; skipping duplicate launch."
  exit 0
fi

echo "Waiting for Docker-in-Docker daemon readiness..."

docker_ready=no
for attempt in $(seq 1 180); do
  if docker info >/dev/null 2>&1; then
    docker_ready=yes
    echo "Docker daemon is ready after attempt $attempt."
    break
  fi
  if (( attempt % 15 == 0 )); then
    echo "Docker daemon is still starting (attempt $attempt/180)."
  fi
  sleep 5
done

if [[ "$docker_ready" != "yes" ]]; then
  echo "Docker daemon did not become ready within 15 minutes. MausBot services were not started." >&2
  echo "Inspect the Codespaces creation log and Docker-in-Docker service logs, then retry with: bash .devcontainer/launch.sh" >&2
  exit 1
fi

exec bash .devcontainer/start.sh
