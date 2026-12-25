#!/usr/bin/env bash
# Crashes every part of the running compose city, and checks that it recovers.
set -euo pipefail

query() { docker compose exec -T database psql -U traffic -tAc "$1"; }
events() { query "SELECT count(*) FROM sensor_events"; }

wait_until() {
  for _ in $(seq 90); do
    if "${@:2}"; then return; fi
    sleep 1
  done
  echo "timed out: $1" >&2
  return 1
}
is_healthy() { curl --fail --silent --output /dev/null http://127.0.0.1:8000/api/health; }
has_more_than() { [ "$(events)" -gt "$1" ]; }
is_queue_empty() {
  docker compose exec -T ingest python - <<'PYTHON'
import os
from smart_traffic.infrastructure.messaging.sqs import connect
names = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
found = connect().get_queue_attributes(
    QueueUrl=os.environ["SMART_TRAFFIC_QUEUE_URL"], AttributeNames=names
)["Attributes"]
raise SystemExit(any(int(found[name]) for name in names))
PYTHON
}

wait_until "the city works" is_healthy
for part in ingest controller connector dashboard queue database; do
  before=$(events)
  echo "crash: $part, after $before events"
  docker compose kill --signal KILL "$part"
  sleep 3
  docker compose up --detach --no-recreate "$part"
  if [ "$part" = queue ]; then
    # The local queue keeps messages only in memory, unlike Amazon SQS.
    query "DELETE FROM sensor_events" > /dev/null
    before=0
  fi
  # Older signs of life of the crashed part do not count any more after this time.
  sleep 12
  wait_until "the city works without a new start of the others" is_healthy
  wait_until "events arrive again" has_more_than "$((before + 30))"
done

docker compose stop connector
wait_until "the queue is empty" is_queue_empty
gaps=$(query "
  SELECT coalesce(sum(last - first + 1 - stored), 0) FROM (
    SELECT max(number) AS last, min(number) AS first, count(*) AS stored FROM (
      SELECT substring(event_id FROM '^(.*)-') AS run,
             substring(event_id FROM '[0-9]+\$')::int AS number
      FROM sensor_events
    ) AS events GROUP BY run
  ) AS runs")
echo "events: $(events), lost: $gaps"
test "$gaps" -eq 0
docker compose start connector
