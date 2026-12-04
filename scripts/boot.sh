#!/bin/sh
# Boot the initramfs on Mjolnir's PVH kernel with the Cloud Hypervisor Mjolnir uses.
set -eu
cd "$(dirname "$0")/.."

KERNEL="${KERNEL:-/var/lib/mjolnir/vmlinux-ch}"
CH="${CLOUD_HYPERVISOR:-/usr/local/bin/cloud-hypervisor}"
MEMORY="${MEMORY:-512M}"
INITRAMFS="${INITRAMFS:-out/initramfs.cpio.gz}"
SERIAL="${SERIAL:-out/serial.log}"

mkdir -p out
rm -f "$SERIAL"

"$CH" \
  --kernel "$KERNEL" \
  --initramfs "$INITRAMFS" \
  --cmdline "console=ttyS0 reboot=k panic=1 rdinit=/init" \
  --cpus boot=1 \
  --memory "size=${MEMORY}" \
  --serial "file=${SERIAL}" \
  --console off
