#!/bin/sh
# Install the same Bun feature probes in each guest image.
set -eu
mkdir -p "$1"
cp guest/checks/flock.js "$1/"
# A script crossing the first 4 KiB page exercises Bun's relative-open path.
{
  printf '%4096s' ''
  echo 'if (Bun.file(import.meta.path).size <= 4096) throw Error("short fixture");'
  echo 'console.log("large-relative: selected");'
} > "$1/large-relative.js"
