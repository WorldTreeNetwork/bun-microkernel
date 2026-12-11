#!/bin/sh
# Boot Bun on the patched Nanos kernel under Cloud Hypervisor.
# The image is attached as persistent memory with its writes discarded, so the file never changes.
# Same contract as scripts/boot.sh: the guest's serial output goes to $SERIAL
# (default out/nanos/serial.log; SERIAL=tty prints it), and APP picks another program in the image.
#
#   SERIAL=tty sh unikernel/nanos/boot.sh                      # runs /app/main.js
#   SERIAL=tty APP=/app/workloads/timer.js sh unikernel/nanos/boot.sh
set -eu
cd "$(dirname "$0")/../.."

KERNEL="${KERNEL:-out/nanos/kernel.img}"
IMAGE="${IMAGE:-out/nanos/bun.img}"
MEMORY="${MEMORY:-512M}"
SERIAL="${SERIAL:-out/nanos/serial.log}"
case "$SERIAL" in
  tty) SERIAL_ARG=tty ;;
  *) rm -f "$SERIAL"; SERIAL_ARG="file=$SERIAL" ;;
esac

CMDLINE=""
if [ -n "${APP:-}" ]; then
  # Nanos applies dotted options from the kernel command line to its manifest.
  CMDLINE="arguments.1=$APP environment.BUN_APP=$APP"
fi

set -- --kernel "$KERNEL" \
  --pmem "file=${IMAGE},discard_writes=on" \
  --cpus boot=1 --memory "size=${MEMORY}" \
  --serial "$SERIAL_ARG" --console off
[ -z "$CMDLINE" ] || set -- "$@" --cmdline "$CMDLINE"
exec "${CLOUD_HYPERVISOR:-cloud-hypervisor}" "$@"
