// Check a running deploy-hello against what the deploy promised.
//
// usage: bun check.ts BASE_URL EXPECTED_KIND [--secret]
//   EXPECTED_KIND  linux | bun-microkernel | any
//   --secret       also require APP_SECRET to be visible to the service
const [base, expected, ...flags] = process.argv.slice(2);
if (!base || !expected) {
  console.error("usage: bun check.ts BASE_URL EXPECTED_KIND [--secret]");
  process.exit(2);
}
const url = (path: string) => new URL(path, base.endsWith("/") ? base : base + "/");
let failed = 0;

async function check(name: string, run: () => Promise<string | null>) {
  try {
    const problem = await run();
    console.log(`${problem ? "FAIL" : "ok  "} ${name}${problem ? `: ${problem}` : ""}`);
    if (problem) failed++;
  } catch (e) {
    console.log(`FAIL ${name}: ${e}`);
    failed++;
  }
}

async function get(path: string, init?: RequestInit) {
  const res = await fetch(url(path), { ...init, signal: AbortSignal.timeout(10_000) });
  return { status: res.status, text: await res.text() };
}

await check("GET / says hello", async () => {
  const r = await get("");
  return r.status === 200 && r.text === "hello from deploy-hello\n" ? null : `${r.status} ${JSON.stringify(r.text)}`;
});

let guest: Record<string, unknown> = {};
await check(`GET /guest reports kind ${expected}`, async () => {
  const r = await get("guest");
  guest = JSON.parse(r.text);
  if (expected !== "any" && guest.kind !== expected) return `kind is ${guest.kind}`;
  return null;
});
console.log(`     ${JSON.stringify(guest)}`);

await check("GET /static/hello.txt serves an extra file", async () => {
  const r = await get("static/hello.txt");
  return r.text === "static file from public/\n" ? null : `${r.status} ${JSON.stringify(r.text)}`;
});

await check("POST /scratch writes and reads back /tmp", async () => {
  const r = await get("scratch", { method: "POST", body: "x".repeat(4096) });
  const body = JSON.parse(r.text);
  return body.wrote === 4096 && body.read_back === true ? null : r.text;
});

if (flags.includes("--secret")) {
  await check("GET /env sees APP_SECRET", async () => {
    const r = await get("env");
    return JSON.parse(r.text).app_secret_present === true ? null : r.text;
  });
}

console.log(failed ? `${failed} check(s) failed` : "all checks passed");
process.exit(failed ? 1 : 0);
