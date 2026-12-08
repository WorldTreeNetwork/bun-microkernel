#!/bin/sh
# Exercise deploy-hello locally or through `mj deploy`.
#
#   sh test.sh local             build, run the bundle alone on this host, check it
#   sh test.sh deploy [KIND]     mj deploy this directory, check the live URL
#
# KIND is the guest the deploy must land on: linux (default, what today's Mjolnir
# does with this manifest) or bun-microkernel (once Mjolnir reads [guest]).
# Set CHECK_SECRET=1 after `mj secrets set deploy-hello APP_SECRET=...` to require
# that the service sees it. Deploy mode needs `mj login` (or the operator socket).
set -eu
cd "$(dirname "$0")"
mode="${1:-local}"
secret=""
[ "${CHECK_SECRET:-0}" = 1 ] && secret="--secret"

case "$mode" in
local)
  bun install --frozen-lockfile
  bun build src/server.ts --target=bun --outfile=dist/server.js
  # Run from a copy holding only what the microkernel image would hold: the bundle and
  # the [guest] files. This proves the bundle needs no node_modules at run time.
  stage="$(mktemp -d)"
  trap 'kill "$pid" 2>/dev/null || true; rm -rf "$stage"' EXIT
  mkdir -p "$stage/app/dist"
  cp dist/server.js "$stage/app/dist/"
  cp -r public "$stage/app/"
  port="${PORT:-3917}"
  (cd "$stage/app" && PORT="$port" exec bun dist/server.js) &
  pid=$!
  for _ in $(seq 50); do
    curl -fs "http://127.0.0.1:$port/" >/dev/null 2>&1 && break
    sleep 0.1
  done
  bun check.ts "http://127.0.0.1:$port" any $secret
  ;;
deploy)
  kind="${2:-linux}"
  url="$(mj deploy .)"
  [ -n "$url" ] || { echo "mj deploy printed no URL" >&2; exit 1; }
  echo "deployed: $url"
  bun check.ts "$url" "$kind" $secret
  ;;
*)
  echo "usage: sh test.sh local | deploy [linux|bun-microkernel]" >&2
  exit 2
  ;;
esac
