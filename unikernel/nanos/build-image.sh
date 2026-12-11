#!/bin/sh
# Build the Nanos root image for Bun: out/nanos/bun.img.
# The tree matches the Linux guest built by scripts/build.sh, without /init and the boot agent:
# /bin/bun, its glibc loader and libraries, /app/main.js, /app/workloads, /etc.
# Run unikernel/nanos/build-kernel.sh first: it provides out/nanos/mkfs.
set -eu
cd "$(dirname "$0")/../.."

BUN="${BUN:-$(command -v bun)}"
BUN="$(readlink -f "$BUN")"
MKFS=out/nanos/mkfs
IMAGE="${IMAGE:-out/nanos/bun.img}"
STAGE=out/nanos/stage
MANIFEST=out/nanos/bun.manifest
[ -x "$MKFS" ] || { echo "$MKFS is missing: run sh unikernel/nanos/build-kernel.sh" >&2; exit 1; }

rm -rf "$STAGE"
sh scripts/build-guest-checks.sh "$STAGE/checks"
printf 'root:x:0:0:root:/root:/bin/false\n' > "$STAGE/passwd"
printf 'root:x:0:\n' > "$STAGE/group"
printf '127.0.0.1 localhost\n::1 localhost\n' > "$STAGE/hosts"

file() { printf '%s:(contents:(host:%s))\n' "$1" "$2"; }
libs() {
  for l in libc.so.6 libm.so.6 libdl.so.2 libpthread.so.0; do
    file "$l" "$(readlink -f "/usr/lib/$l")"
  done
}
{
  echo '('
  echo 'children:('
  echo 'bin:(children:('; file bun "$BUN"; echo '))'
  echo 'app:(children:('
  file main.js "$PWD/guest/main.js"
  echo 'checks:(children:('
  for w in "$STAGE"/checks/*.js; do file "$(basename "$w")" "$PWD/$w"; done
  echo '))'
  echo 'workloads:(children:('
  for w in guest/workloads/*.js; do file "$(basename "$w")" "$PWD/$w"; done
  echo '))))'
  echo 'lib:(children:('; libs; echo '))'
  echo 'usr:(children:(lib:(children:('; libs; echo '))))'
  echo 'lib64:(children:('; file ld-linux-x86-64.so.2 "$(readlink -f /usr/lib64/ld-linux-x86-64.so.2)"; echo '))'
  echo 'etc:(children:('
  file passwd "$PWD/$STAGE/passwd"; file group "$PWD/$STAGE/group"; file hosts "$PWD/$STAGE/hosts"
  echo '))'
  echo 'tmp:(children:())'
  echo 'root:(children:())'
  echo ')'
  echo 'program:/bin/bun'
  # The launcher replaces argument 1 on the kernel command line to pick another program.
  echo 'arguments:[bun /app/main.js]'
  # The same environment the Linux guest's PID 1 gives Bun.
  echo 'environment:(PATH:/bin HOME:/root TERM:linux TMPDIR:/tmp BUN_APP:/app/main.js)'
  # Print "bun-microkernel: init" and "bun-microkernel: exit N" or "signal N", as PID 1 does on Linux.
  echo 'exit_report:bun-microkernel'
  echo ')'
} > "$MANIFEST"

rm -f "$IMAGE"
# The boot sector gives the image the partition table Nanos looks for to find its root.
# The kernel copy inside the image also lets a BIOS boot it; Cloud Hypervisor loads KERNEL directly.
"$MKFS" -b out/nanos/boot.img -k out/nanos/kernel.img "$IMAGE" < "$MANIFEST" > out/nanos/mkfs.log
# Cloud Hypervisor maps a pmem file in 2 MiB units.
size=$(stat -c %s "$IMAGE")
unit=$((2 * 1024 * 1024))
truncate -s $(( (size + unit - 1) / unit * unit )) "$IMAGE"
ls -l "$IMAGE"
sha256sum "$IMAGE"
