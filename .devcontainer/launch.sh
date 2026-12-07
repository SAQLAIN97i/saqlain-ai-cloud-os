#!/usr/bin/env bash
# Keep Codespaces lifecycle hooks short and recoverable. Runtime startup can
# download model weights and build several images, so it must not block VS Code.
set -u
cd "$(dirname "$0")/.."

mkdir -p logs
log_file="logs/codespaces-start.log"
pid_file="logs/codespaces-start.pid"

if ! command -v docker >/dev/null 2>&1; then
  printf '%s\n' "Docker CLI is unavailable in this container; MausBot services were not started." \
    "Check the Dev Container creation log and Docker-in-Docker feature installation, then rebuild the container." \
    "This is a diagnostic condition, not a reason to make the Codespaces editor unavailable." | tee -a "$log_file"
  exit 0
fi

docker_ready=no
for attempt in $(seq 1 30); do
  if docker info >/dev/null 2>&1; then
    docker_ready=yes
    break
  fi
  sleep 2
done
if [[ "$docker_ready" != "yes" ]]; then
  printf '%s\n' "Docker CLI is installed but the Docker daemon did not become ready within 60 seconds; MausBot startup was skipped." \
    "Inspect Docker-in-Docker startup logs, then retry with: bash .devcontainer/launch.sh" | tee -a "$log_file"
  exit 0
fi

if [[ -f "$pid_file" ]]; then
  old_pid="$(cat "$pid_file" 2>/dev/null || true)"
  if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
    echo "MausBot startup is already running (PID $old_pid)." | tee -a "$log_file"
    exit 0
  fi
fi

nohup bash .devcontainer/start.sh >>"$log_file" 2>&1 </dev/null &
startup_pid=$!
printf '%s\n' "$startup_pid" >"$pid_file"
echo "MausBot startup launched in background (PID $startup_pid). Log: $log_file"
