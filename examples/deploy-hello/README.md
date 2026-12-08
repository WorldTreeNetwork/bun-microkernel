# deploy-hello

A Bun HTTP service for testing `mj deploy` with the bun-microkernel guest. Its
`mjolnir.toml` asks for `[guest] base = "bun-microkernel"`, so Mjolnir builds it in an
`ubuntu-24.04` build VM and serves it from the microkernel guest. Without `[guest]` the
same app deploys to an ordinary Linux VM. The Mjolnir change is
`openspec/changes/add-bun-microkernel-guest` in the Mjolnir repo.

| Endpoint | Checks |
| --- | --- |
| `GET /` | the service answers |
| `GET /guest` | which guest it runs on: `kind` is `bun-microkernel` when PID 1 is our `/init` on a pmem root, else `linux` |
| `GET /static/hello.txt` | a `[guest] files` entry made it into the image |
| `POST /scratch` | `/tmp` is writable within one boot |
| `GET /env` | whether `APP_SECRET` is visible (never its value) |

```sh
sh test.sh local                      # build, run the bundle alone on this host
mj login && sh test.sh deploy bun-microkernel   # acceptance check
sh test.sh deploy                     # without [guest], it must land on linux
mj secrets set deploy-hello APP_SECRET=x && CHECK_SECRET=1 sh test.sh deploy bun-microkernel
```

Local mode runs the bundle from a directory holding only `dist/server.js` and `public/`,
the same files the microkernel image would get, so it shows the bundle needs no
`node_modules`.
