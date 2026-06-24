#!/usr/bin/env sh
set -eu

API_URL="${API_URL:-http://localhost/api/health}"
REQUIRED_SERVICES="${REQUIRED_SERVICES:-postgres redis minio api worker web proxy}"

failed=0
for service in $REQUIRED_SERVICES; do
  health="$(docker compose ps --format json "$service" 2>/dev/null | sed -n 's/.*"Health":"\([^"]*\)".*/\1/p' | head -n 1)"
  state="$(docker compose ps --format json "$service" 2>/dev/null | sed -n 's/.*"State":"\([^"]*\)".*/\1/p' | head -n 1)"
  if [ "$health" = "healthy" ] || { [ -z "$health" ] && [ "$state" = "running" ]; }; then
    echo "ok: $service"
  else
    echo "ALERT service_unhealthy service=$service state=${state:-unknown} health=${health:-unknown}" >&2
    failed=1
  fi
done

if ! curl -fsS "$API_URL" >/dev/null; then
  echo "ALERT api_healthcheck_failed url=$API_URL" >&2
  failed=1
else
  echo "ok: api endpoint"
fi

exit "$failed"
