#!/bin/sh
# Fetch Nanos at a pinned commit, apply patches/, and build its kernel and image tool.
# Result: out/nanos/kernel.img, out/nanos/mkfs and out/nanos/boot.img.
#
# Needs git, make, gcc and ld. nasm is built into out/tools if it is not installed.
set -eu
cd "$(dirname "$0")/../.."
TOP="$PWD"

NANOS_REPO="${NANOS_REPO:-https://github.com/nanovms/nanos.git}"
NANOS_COMMIT="${NANOS_COMMIT:-70f021e9c78bf65345dd8bdf96074f9b98835d4d}"
NASM_VERSION=2.16.03
# Read-ahead after file reads and file-backed page faults, in bytes. 0 turns it off:
# on a pmem root there is no I/O latency to hide, and reading ahead only adds copies.
READAHEAD="${READAHEAD:-0}"
SRC="$TOP/out/nanos/src"
PATCHES="$TOP/unikernel/nanos/patches"

mkdir -p "$TOP/out/nanos" "$TOP/out/tools"

if ! command -v nasm >/dev/null 2>&1; then
  NASM_DIR="$TOP/out/tools/nasm-$NASM_VERSION"
  if [ ! -x "$NASM_DIR/nasm" ]; then
    echo "building nasm $NASM_VERSION into out/tools" >&2
    curl -sSfL "https://www.nasm.us/pub/nasm/releasebuilds/$NASM_VERSION/nasm-$NASM_VERSION.tar.xz" \
      -o "$TOP/out/tools/nasm.tar.xz"
    tar -C "$TOP/out/tools" -xf "$TOP/out/tools/nasm.tar.xz"
    (cd "$NASM_DIR" && ./configure >/dev/null && make -j"$(nproc)" nasm >/dev/null)
  fi
  PATH="$NASM_DIR:$PATH"
fi

if [ ! -d "$SRC/.git" ]; then
  git init -q "$SRC"
  git -C "$SRC" remote add origin "$NANOS_REPO"
fi
if [ "$(git -C "$SRC" rev-parse -q --verify HEAD 2>/dev/null || true)" != "$NANOS_COMMIT" ]; then
  git -C "$SRC" fetch -q --depth 1 origin "$NANOS_COMMIT"
  git -C "$SRC" checkout -q -f FETCH_HEAD
fi
# Start from the pinned tree every time, so the patches always apply the same way.
git -C "$SRC" reset -q --hard "$NANOS_COMMIT"
git -C "$SRC" clean -q -fd src platform
for p in "$PATCHES"/*.patch; do
  git -C "$SRC" apply "$p"
done

# Set the read-ahead size in the source: passing CFLAGS would also reach the 32-bit boot stage.
sed -i "s|^#define FILE_READAHEAD_DEFAULT .*|#define FILE_READAHEAD_DEFAULT  ($READAHEAD)|" "$SRC/src/unix/unix_internal.h"
grep -q "^#define FILE_READAHEAD_DEFAULT  ($READAHEAD)\$" "$SRC/src/unix/unix_internal.h"

make -C "$SRC" -j"$(nproc)" kernel mkfs > "$TOP/out/nanos/build.log" 2>&1 || {
  tail -30 "$TOP/out/nanos/build.log" >&2
  exit 1
}
cp "$SRC/output/platform/pc/bin/kernel.img" "$TOP/out/nanos/kernel.img"
cp "$SRC/output/tools/bin/mkfs" "$TOP/out/nanos/mkfs"
cp "$SRC/output/platform/pc/boot/boot.img" "$TOP/out/nanos/boot.img"
ls -l "$TOP/out/nanos/kernel.img" "$TOP/out/nanos/mkfs" "$TOP/out/nanos/boot.img"
