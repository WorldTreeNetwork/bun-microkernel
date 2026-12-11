#!/bin/sh
# Build the guest kernel from Cloud Hypervisor's Linux branch with only the options in
# kernel/bun-guest.config turned on. That file is generated from kernel/features.toml.
# Output is the stripped ELF that PVH boots, and beside it the resolved configuration
# (.config), the symbol map (.map) and the feature table for the host (.features.json).
# Usage: sh scripts/build-kernel.sh [fragment] [output]
set -eu
cd "$(dirname "$0")/.."
[ -n "${1:-}" ] || python3 scripts/features.py generate
FRAGMENT="$(realpath "${1:-kernel/bun-guest.config}")"
OUTPUT="${2:-out/kernel/vmlinux-min}"
BRANCH="${KERNEL_BRANCH:-ch-6.12.8}"
SRC="${KERNEL_SRC:-out/kernel/linux}"
BUILD="${KERNEL_BUILD:-out/kernel/build-$(basename "$OUTPUT")}"

mkdir -p out/kernel "$BUILD"
[ -d "$SRC" ] || git clone --depth 1 -b "$BRANCH" https://github.com/cloud-hypervisor/linux.git "$SRC"
SRC="$(realpath "$SRC")"
BUILD="$(realpath "$BUILD")"

KCONFIG_ALLCONFIG="$FRAGMENT" make -s -C "$SRC" O="$BUILD" allnoconfig

# Every option the fragment asks for must survive dependency resolution.
missing=0
for line in $(grep '^CONFIG_' "$FRAGMENT"); do
  grep -qx "$line" "$BUILD/.config" || { echo "not set after resolution: $line" >&2; missing=1; }
done
[ "$missing" = 0 ] || exit 1

# Fixed build identity, so the same source, fragment and compiler give the same file.
# Without KBUILD_BUILD_VERSION the banner counts the builds made in the directory.
export KBUILD_BUILD_TIMESTAMP="1970-01-01 00:00:00 UTC" KBUILD_BUILD_USER=build KBUILD_BUILD_HOST=bun-microkernel
export KBUILD_BUILD_VERSION=1
# The assembler flag drops a note section that Cloud Hypervisor's PVH loader rejects.
KCFLAGS="-Wa,-mx86-used-note=no" make -s -C "$SRC" O="$BUILD" -j"$(nproc)" vmlinux
objcopy -R .comment -S "$BUILD/vmlinux" "$OUTPUT"
cp "$BUILD/.config" "$OUTPUT.config"
cp "$BUILD/System.map" "$OUTPUT.map"
[ -n "${1:-}" ] || python3 scripts/features.py manifest "$OUTPUT" > "$OUTPUT.features.json"
ls -l "$OUTPUT"
size "$BUILD/vmlinux"
