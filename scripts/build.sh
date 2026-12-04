#!/bin/sh
# Build a gzip newc initramfs: static pid 1, the host bun binary, its glibc loader.
set -eu
cd "$(dirname "$0")/.."

BUN="${BUN:-$(command -v bun)}"
ROOT="out/rootfs"
INITRAMFS="out/initramfs.cpio.gz"

rm -rf "$ROOT"
mkdir -p "$ROOT/bin" "$ROOT/app" "$ROOT/lib64" "$ROOT/usr/lib" "$ROOT/etc" "$ROOT/proc" "$ROOT/sys" "$ROOT/tmp" "$ROOT/root"

musl-gcc -static -Os -s -Wall -Wextra -o "$ROOT/init" guest/init.c
cp guest/main.js "$ROOT/app/main.js"
cp "$BUN" "$ROOT/bin/bun"
chmod 755 "$ROOT/init" "$ROOT/bin/bun"

# DT_NEEDED names only. The loader searches /lib and /usr/lib. No ld.so.cache.
mkdir -p "$ROOT/lib"
cp -L /usr/lib/libc.so.6 /usr/lib/libm.so.6 /usr/lib/libdl.so.2 /usr/lib/libpthread.so.0 "$ROOT/usr/lib/"
cp -L /usr/lib/libc.so.6 /usr/lib/libm.so.6 /usr/lib/libdl.so.2 /usr/lib/libpthread.so.0 "$ROOT/lib/"
cp -L /usr/lib64/ld-linux-x86-64.so.2 "$ROOT/lib64/ld-linux-x86-64.so.2"
chmod 755 "$ROOT/lib64/ld-linux-x86-64.so.2" "$ROOT/usr/lib/"*.so* "$ROOT/lib/"*.so*

printf 'root:x:0:0:root:/root:/bin/false\n' > "$ROOT/etc/passwd"
printf 'root:x:0:\n' > "$ROOT/etc/group"

python3 scripts/pack-cpio.py "$ROOT" out/initramfs.cpio
gzip -9 -c out/initramfs.cpio > "$INITRAMFS"
rm -f out/initramfs.cpio

echo "initramfs $INITRAMFS"
ls -lh "$ROOT/bin/bun" "$INITRAMFS"
