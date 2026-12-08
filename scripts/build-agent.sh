#!/bin/sh
# Build Mjolnir's boot agent from source as a static musl binary for the guest image.
# The agent answers Mjolnir over vsock: readiness pings, CRNG reseed and wall-clock
# set after a snapshot restore, VM generation ID, and a console.
set -eu
cd "$(dirname "$0")/.."

MJOLNIR_SRC="${MJOLNIR_SRC:-../mjolnir}"
OUT="$PWD/out/mjolnir-boot-agent"
TARGET_DIR="$PWD/out/agent-target"

(cd "$MJOLNIR_SRC/native" &&
  CARGO_TARGET_DIR="$TARGET_DIR" cargo build --release --locked \
    --target x86_64-unknown-linux-musl -p mjolnir-guest-agent \
    --bin mjolnir-boot-agent --no-default-features --features boot)
strip -o "$OUT" "$TARGET_DIR/x86_64-unknown-linux-musl/release/mjolnir-boot-agent"
printf '%s\n' "$(git -C "$MJOLNIR_SRC" describe --always --dirty)" > "$OUT.revision"
ls -l "$OUT"
echo "built from mjolnir $(cat "$OUT.revision")"
