#!/bin/sh
# Host-side unit tests for the environment frame v1 parser in guest/envframe.h.
set -eu
cd "$(dirname "$0")/.."
mkdir -p out
CC="${CC:-cc}"
"$CC" -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined \
  -o out/test_envframe guest/test_envframe.c
./out/test_envframe
# The same tests under musl, the libc /init is built with.
if command -v musl-gcc >/dev/null 2>&1; then
  musl-gcc -static -O1 -Wall -Wextra -Werror -o out/test_envframe_musl guest/test_envframe.c
  ./out/test_envframe_musl
fi
