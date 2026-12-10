#!/bin/sh
set -eu
TASK_REPO_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$TASK_REPO_ROOT"
docker compose -f react/docker-compose.yml config --quiet
docker compose -f react/docker-compose.yml build
for service in collector archive-api; do
  case "$service" in collector) directory=collector ;; *) directory=archive ;; esac
  docker compose -f react/docker-compose.yml run --rm --no-deps --entrypoint python3 \
    -v "$TASK_REPO_ROOT/react/$directory:/app:ro" "$service" \
    -m unittest discover -s /app/tests -v
done
CI=true npm --prefix "$TASK_REPO_ROOT/react" test -- --watchAll=false --runInBand
CI=true npm --prefix "$TASK_REPO_ROOT/react" run build
