#!/usr/bin/env bash
# Return immediately from the Codespaces lifecycle hook. The supervisor waits
# for Docker-in-Docker asynchronously and then starts the complete MausBot stack.
set -u
cd "$(dirname "$0")/.."

mkdir -p logs
log_file="logs/codespaces-start.log"

if ! command -v docker >/dev/null 2>&1; then
  printf '%s\n' "Docker CLI is missing from this Dev Container." \
    "The Docker-in-Docker feature may not have installed correctly. Inspect the Codespaces creation log and rebuild the container after correcting the feature configuration." | tee -a "$log_file"
  exit 0
fi

nohup bash .devcontainer/startup-supervisor.sh >>"$log_file" 2>&1 </dev/null &
echo "MausBot startup supervisor launched in background (PID $!). Log: $log_file"
