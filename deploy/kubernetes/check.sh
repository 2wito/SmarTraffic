#!/usr/bin/env bash
# Deletes every part of the city in the cluster, and checks that it recovers by itself.
set -euo pipefail

k() { kubectl --namespace smart-traffic "$@"; }
query() { k exec database-0 -- psql -U traffic -tAc "$1"; }
wait_for_pods() {
  k rollout status statefulset --timeout 300s
  k rollout status deployment --timeout 300s
} > /dev/null
events() { query "SELECT count(*) FROM sensor_events"; }
greens() { query "SELECT count(*) FROM green_periods"; }

wait_until() {
  for _ in $(seq 120); do
    if "${@:2}" 2> /dev/null; then return; fi
    sleep 1
  done
  echo "timed out: $1" >&2
  return 1
}
has_more_events_than() { [ "$(events)" -gt "$1" ]; }
has_more_greens_than() { [ "$(greens)" -gt "$1" ]; }
are_all_parts_alive() {
  [ "$(query "SELECT count(*) FROM heartbeats WHERE seen_at > now() - interval '5 seconds'")" = 3 ]
}

wait_for_pods
wait_until "all parts are alive" are_all_parts_alive

for part in connector ingest controller dashboard queue database; do
  before_events=$(events) before_greens=$(greens)
  echo "delete all pods of: $part, after $before_events events and $before_greens greens"
  k delete pod --selector "app.kubernetes.io/name=$part" --grace-period 1 --wait=true
  wait_for_pods
  wait_until "all parts are alive" are_all_parts_alive
  wait_until "events arrive" has_more_events_than "$((before_events + 30))"
  wait_until "the lights change" has_more_greens_than "$((before_greens + 3))"
done

echo "one of two controllers fails"
before=$(greens)
k delete pod --grace-period 0 --force --wait=false \
  "$(k get pods --selector app.kubernetes.io/name=controller --output jsonpath='{.items[0].metadata.name}')"
wait_until "the lights change" has_more_greens_than "$((before + 3))"

k port-forward service/dashboard 18000:80 > /dev/null &
trap 'kill %1' EXIT
wait_until "the dashboard answers" curl --fail --silent --output /dev/null \
  http://localhost:18000/api/health
k get pods
echo "The city recovered from everything."
