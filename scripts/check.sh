#!/bin/sh
# Check the feature table, then boot once and require the hello line and a clean power-off.
set -eu
cd "$(dirname "$0")/.."

python3 scripts/features.py check
timeout "${TIMEOUT:-20}" sh scripts/boot.sh
grep -q "bun-microkernel: hello" out/serial.log
grep -q "bun-microkernel: exit 0" out/serial.log
echo "ok"
