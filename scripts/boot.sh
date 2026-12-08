#!/bin/sh
# Boot the guest on Mjolnir's PVH kernel with the Cloud Hypervisor Mjolnir uses.
# ROOT_MODE=pmem maps the ext4 image as a DAX root; ROOT_MODE=initramfs unpacks the cpio archive.
set -eu
cd "$(dirname "$0")/.."
. scripts/defaults.sh

KERNEL="${KERNEL:-/var/lib/mjolnir/vmlinux-ch}"
CH="${CLOUD_HYPERVISOR:-/usr/local/bin/cloud-hypervisor}"
MEMORY="${MEMORY:-512M}"
ROOT_MODE="${ROOT_MODE:-$ROOT_MODE_DEFAULT}"
SERIAL="${SERIAL:-out/serial.log}"
# quiet keeps kernel warnings and panics but skips ~19 kB of boot log on the emulated UART.
BASE="console=ttyS0 reboot=k panic=1 quiet"

case "$ROOT_MODE" in
  pmem)
    ROOTFS="${ROOTFS:-out/rootfs.ext4}"
    # discard_writes maps the image privately: the guest can write, the file never changes.
    set -- --pmem "file=${ROOTFS},discard_writes=on"
    DEFAULT_CMDLINE="$BASE root=/dev/pmem0 rw rootfstype=ext4 rootflags=dax init=/init"
    ;;
  initramfs)
    # Older builds produced only the compressed archive.
    if [ -z "${INITRAMFS:-}" ]; then
      INITRAMFS=out/initramfs.cpio
      [ -f "$INITRAMFS" ] || INITRAMFS=out/initramfs.cpio.gz
    fi
    set -- --initramfs "$INITRAMFS"
    DEFAULT_CMDLINE="$BASE rdinit=/init"
    ;;
  *)
    echo "ROOT_MODE must be pmem or initramfs" >&2
    exit 2
    ;;
esac
CMDLINE="${CMDLINE:-$DEFAULT_CMDLINE}"
# Kernel initcalls to skip, comma-separated. Unset uses the default; empty skips none.
INITCALL_BLACKLIST="${INITCALL_BLACKLIST-$INITCALL_BLACKLIST_DEFAULT}"
[ -z "$INITCALL_BLACKLIST" ] || CMDLINE="$CMDLINE initcall_blacklist=$INITCALL_BLACKLIST"
# APP selects another program already in the image, e.g. /app/workloads/timer.js.
[ -z "${APP:-}" ] || CMDLINE="$CMDLINE BUN_APP=$APP"

mkdir -p out
rm -f "$SERIAL"
# Host socket for the guest agent's vsock device. Unset uses the default; empty attaches
# no device, and the guest then does not start the agent. Unix socket paths are limited
# to 107 bytes, so a relative path under the repository is the default.
AGENT_VSOCK="${AGENT_VSOCK-$AGENT_VSOCK_DEFAULT}"
if [ -n "$AGENT_VSOCK" ]; then
  rm -f "$AGENT_VSOCK"
  set -- "$@" --vsock "cid=${AGENT_CID:-3},socket=${AGENT_VSOCK}"
fi

exec "$CH" \
  --kernel "$KERNEL" \
  "$@" \
  --cmdline "$CMDLINE" \
  --cpus boot=1 \
  --memory "size=${MEMORY}" \
  --serial "file=${SERIAL}" \
  --console off
