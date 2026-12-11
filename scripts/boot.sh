#!/bin/sh
# Boot the guest with the Cloud Hypervisor Mjolnir uses.
# ROOT_MODE=pmem maps the ext4 image as a DAX root; ROOT_MODE=initramfs unpacks the cpio archive.
# The command line comes from kernel/features.toml through scripts/features.sh. A boot
# that sets its own words is checked against that table first.
set -eu
cd "$(dirname "$0")/.."
. scripts/defaults.sh
. scripts/features.sh

KERNEL="${KERNEL:-$KERNEL_DEFAULT}"
if [ ! -f "$KERNEL" ]; then
  echo "kernel $KERNEL is missing: build it with sh scripts/build-kernel.sh, or set KERNEL=" >&2
  exit 2
fi
CH="${CLOUD_HYPERVISOR:-/usr/local/bin/cloud-hypervisor}"
MEMORY="${MEMORY:-512M}"
# Whether the host may back guest RAM with transparent huge pages: on or off.
GUEST_THP="${GUEST_THP:-$GUEST_THP_DEFAULT}"
ROOT_MODE="${ROOT_MODE:-$ROOT_MODE_DEFAULT}"
SERIAL="${SERIAL:-out/serial.log}"
CPUS="${CPUS:-1}"
DEVICES="serial $ROOT_MODE"

case "$ROOT_MODE" in
  pmem)
    ROOTFS="${ROOTFS:-out/rootfs.ext4}"
    # discard_writes maps the image privately: the guest can write, the file never changes.
    set -- --pmem "file=${ROOTFS},discard_writes=on"
    DEFAULT_CMDLINE="$CMDLINE_PMEM"
    ;;
  initramfs)
    # Older builds produced only the compressed archive.
    if [ -z "${INITRAMFS:-}" ]; then
      INITRAMFS=out/initramfs.cpio
      [ -f "$INITRAMFS" ] || INITRAMFS=out/initramfs.cpio.gz
    fi
    set -- --initramfs "$INITRAMFS"
    DEFAULT_CMDLINE="$CMDLINE_INITRAMFS"
    ;;
  *)
    echo "ROOT_MODE must be pmem or initramfs" >&2
    exit 2
    ;;
esac
# Words the caller chose are checked against the feature table; the default is not,
# because scripts/check.sh already checks it.
CHECK_WORDS="${CMDLINE:+1}"
CMDLINE="${CMDLINE:-$DEFAULT_CMDLINE}"
# Kernel initcalls to skip, comma-separated. Unset uses the default; empty skips none.
INITCALL_BLACKLIST="${INITCALL_BLACKLIST-$INITCALL_BLACKLIST_DEFAULT}"
[ -z "$INITCALL_BLACKLIST" ] || CMDLINE="$CMDLINE initcall_blacklist=$INITCALL_BLACKLIST"
# Extra kernel command-line words. Unset uses the default; empty adds none.
CMDLINE_EXTRA="${CMDLINE_EXTRA-$CMDLINE_EXTRA_DEFAULT}"
if [ -n "$CMDLINE_EXTRA" ]; then
  CMDLINE="$CMDLINE $CMDLINE_EXTRA"
  CHECK_WORDS=1
fi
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
  DEVICES="$DEVICES vsock"
fi

# FEATURE_OVERRIDE=1 boots a combination the table refuses, after printing why it does.
if [ -n "$CHECK_WORDS" ] || [ "$CPUS" -gt "$MAX_VCPUS" ]; then
  if ! python3 scripts/features.py validate --devices "$DEVICES" --vcpus "$CPUS" "$CMDLINE"; then
    if [ -z "${FEATURE_OVERRIDE:-}" ]; then
      echo "refused by kernel/features.toml; FEATURE_OVERRIDE=1 boots it anyway" >&2
      exit 2
    fi
    echo "FEATURE_OVERRIDE is set: booting it anyway" >&2
  fi
fi

exec "$CH" \
  --kernel "$KERNEL" \
  "$@" \
  --cmdline "$CMDLINE" \
  --cpus "boot=${CPUS}" \
  --memory "size=${MEMORY},thp=${GUEST_THP}" \
  --serial "file=${SERIAL}" \
  --console off
