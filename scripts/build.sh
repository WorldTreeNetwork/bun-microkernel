#!/bin/sh
# Build the guest tree (static pid 1, the host bun binary, its glibc loader) and pack it
# as an ext4 root image plus raw and gzip newc initramfs images.
set -eu
cd "$(dirname "$0")/.."

BUN="${BUN:-$(command -v bun)}"
ROOT="out/rootfs"
INITRAMFS="out/initramfs.cpio"
ROOTFS="out/rootfs.ext4"
ROOTFS_SIZE="${ROOTFS_SIZE:-512M}"
# Mjolnir's boot agent, from scripts/build-agent.sh. Set AGENT= to build an image without it.
AGENT="${AGENT-out/mjolnir-boot-agent}"
if [ -n "$AGENT" ] && [ ! -f "$AGENT" ]; then
  echo "$AGENT is missing: run sh scripts/build-agent.sh, or set AGENT= to build without it" >&2
  exit 1
fi

rm -rf "$ROOT"
mkdir -p "$ROOT/bin" "$ROOT/app" "$ROOT/lib64" "$ROOT/usr/lib" "$ROOT/etc" "$ROOT/proc" "$ROOT/sys" "$ROOT/tmp" "$ROOT/root" "$ROOT/dev" "$ROOT/app/workloads"

musl-gcc -static -Os -s -Wall -Wextra -o "$ROOT/init" guest/init.c
sh scripts/build-guest-checks.sh "$ROOT/app/checks"
cp guest/main.js "$ROOT/app/main.js"
cp guest/workloads/*.js "$ROOT/app/workloads/"
cp "$BUN" "$ROOT/bin/bun"
chmod 755 "$ROOT/init" "$ROOT/bin/bun"
if [ -n "$AGENT" ]; then
  cp "$AGENT" "$ROOT/bin/mjolnir-boot-agent"
  chmod 755 "$ROOT/bin/mjolnir-boot-agent"
fi

# DT_NEEDED names only. The loader searches /lib and /usr/lib. No ld.so.cache.
mkdir -p "$ROOT/lib"
cp -L /usr/lib/libc.so.6 /usr/lib/libm.so.6 /usr/lib/libdl.so.2 /usr/lib/libpthread.so.0 "$ROOT/usr/lib/"
cp -L /usr/lib/libc.so.6 /usr/lib/libm.so.6 /usr/lib/libdl.so.2 /usr/lib/libpthread.so.0 "$ROOT/lib/"
cp -L /usr/lib64/ld-linux-x86-64.so.2 "$ROOT/lib64/ld-linux-x86-64.so.2"
chmod 755 "$ROOT/lib64/ld-linux-x86-64.so.2" "$ROOT/usr/lib/"*.so* "$ROOT/lib/"*.so*

printf 'root:x:0:0:root:/root:/bin/false\n' > "$ROOT/etc/passwd"
printf 'root:x:0:\n' > "$ROOT/etc/group"
# localhost for both resolvers. /etc/resolv.conf is not shipped: /init writes it from
# /proc/net/pnp when the kernel's ip= option configured DNS servers.
printf '127.0.0.1 localhost\n::1 localhost\n' > "$ROOT/etc/hosts"

python3 scripts/pack-cpio.py "$ROOT" "$INITRAMFS"
gzip -9 -c "$INITRAMFS" > "$INITRAMFS.gz"


# The same tree as an ext4 image for the pmem root. The user namespace makes every file
# root-owned as in the cpio archive; 4 KiB blocks are required for DAX. The file is sparse.
rm -f "$ROOTFS"
unshare -r mke2fs -q -t ext4 -b 4096 -m 0 -O ^has_journal -E root_owner=0:0 \
  -U 6b2f1c1e-0000-4000-8000-62756e6d6b72 -d "$ROOT" "$ROOTFS" "$ROOTFS_SIZE"
debugfs -w -R "rmdir /lost+found" "$ROOTFS" >/dev/null 2>&1

ls -lh "$INITRAMFS" "$INITRAMFS.gz" "$ROOTFS" "$ROOT/bin/bun"
