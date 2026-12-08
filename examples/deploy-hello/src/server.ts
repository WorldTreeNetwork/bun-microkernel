// A small HTTP service for checking `mj deploy` against the bun-microkernel guest.
//
// It answers on every guest kind. /guest reports facts about the machine it runs on, so
// a test can tell an ordinary Linux service VM from the microkernel without trusting
// the deploy's own output.
import { Hono } from "hono";
import { readFileSync, writeFileSync } from "node:fs";

const port = Number(process.env.PORT ?? 3000);
// After bundling this file is dist/server.js, so public/ sits one level up.
const publicDir = new URL("../public/", import.meta.url);
const started = Date.now();

function read(path: string): string | null {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

function guest() {
  const cmdline = read("/proc/cmdline")?.trim() ?? null;
  const pid1 = read("/proc/1/comm")?.trim() ?? null;
  // The microkernel boots from a pmem root and runs Bun as the only child of /init.
  const microkernel = !!cmdline?.includes("root=/dev/pmem0") && process.ppid === 1;
  return {
    kind: microkernel ? "bun-microkernel" : "linux",
    bun: Bun.version,
    pid: process.pid,
    ppid: process.ppid,
    pid1,
    // Markers only: a command line can carry configuration that should not be published.
    pmem_root: !!cmdline?.includes("root=/dev/pmem0"),
    initcall_blacklist: !!cmdline?.includes("initcall_blacklist="),
    kernel: read("/proc/sys/kernel/osrelease")?.trim() ?? null,
    uptime_s: Number(read("/proc/uptime")?.split(" ")[0] ?? NaN),
    started_ms_ago: Date.now() - started,
  };
}

const app = new Hono();

app.get("/", (c) => c.text("hello from deploy-hello\n"));
app.get("/guest", (c) => c.json(guest()));
// Never echo a secret. Report only whether the service could see it.
app.get("/env", (c) =>
  c.json({
    greeting: process.env.GREETING ?? null,
    app_secret_present: !!process.env.APP_SECRET,
  }),
);
app.get("/static/:name", (c) => {
  const name = c.req.param("name");
  if (!/^[\w.-]+$/.test(name)) return c.text("bad name\n", 400);
  const body = read(new URL(name, publicDir).pathname);
  return body === null ? c.text("not found\n", 404) : c.text(body);
});
// The microkernel's root is writable but not kept, so this shows writes work within one boot.
app.post("/scratch", async (c) => {
  const body = await c.req.text();
  writeFileSync("/tmp/deploy-hello-scratch", body);
  return c.json({ wrote: body.length, read_back: read("/tmp/deploy-hello-scratch") === body });
});

Bun.serve({ hostname: "0.0.0.0", port, fetch: app.fetch });
console.log(`deploy-hello: listening on ${port}`);
