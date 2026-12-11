#!/bin/sh
# Run the hello and every workload program on Nanos and save each serial log to
# out/nanos/corpus/<name>.log. A program that does not finish in TIMEOUT seconds is killed.
set -u
cd "$(dirname "$0")/../.."
OUT=out/nanos/corpus
TIMEOUT="${TIMEOUT:-20}"
mkdir -p "$OUT"
for app in /app/main.js $(ls guest/workloads/*.js | sed 's|^guest|/app|'); do
  name=$(basename "$app" .js)
  start=$(date +%s%N)
  APP="$app" SERIAL="$OUT/$name.log" timeout "$TIMEOUT" sh unikernel/nanos/boot.sh >/dev/null 2>&1
  rc=$?
  ms=$(( ($(date +%s%N) - start) / 1000000 ))
  printf '%-10s hypervisor exit %-3s %5s ms  %s lines\n' "$name" "$rc" "$ms" "$(wc -l < "$OUT/$name.log")"
done
