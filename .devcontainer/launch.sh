#!/usr/bin/env bash
# Return immediately from the Codespaces lifecycle hook. The supervisor waits
# for Docker-in-Docker asynchronously and then starts the complete MausBot stack.
set -u
cd "$(dirname "$0")/.."

mkdir -p logs
log_file="logs/codespaces-start.log"
pid_file="logs/codespaces-start.pid"

if ! command -v docker >/dev/null 2>&1; then
  printf '%s\n' "Docker CLI is missing from this Dev Container." \
    "The Docker-in-Docker feature may not have installed correctly. Inspect the Codespaces creation log and rebuild the container after correcting the feature configuration." | tee -a "$log_file"
  exit 0
fi

if [[ -f "$pid_file" ]]; then
  old_pid="$(cat "$pid_file" 2>/dev/null || true)"
  if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
    echo "MausBot startup supervisor is already running (PID $old_pid)." | tee -a "$log_file"
    exit 0
  fi
fi

nohup bash .devcontainer/startup-supervisor.sh >>"$log_file" 2>&1 </dev/null &
startup_pid=$!
printf '%s\n' "$startup_pid" >"$pid_file"
echo "MausBot startup supervisor launched in background (PID $startup_pid). Log: $log_file"
