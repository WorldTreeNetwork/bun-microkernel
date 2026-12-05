// Randomness and clocks: the parts of the guest that depend on RNG and clocksource drivers.
import { createHash, randomBytes, randomUUID } from "node:crypto";

const a = randomBytes(32);
const b = randomBytes(32);
console.log(`entropy: randomBytes length=${a.length} distinct=${!a.equals(b)}`);
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
console.log(`entropy: randomUUID v4=${uuid.test(randomUUID())}`);
const words = crypto.getRandomValues(new Uint32Array(8));
console.log(`entropy: getRandomValues nonzero=${words.some((w) => w !== 0)}`);
console.log(`entropy: sha256=${createHash("sha256").update("bun-microkernel").digest("hex")}`);
const subtle = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("bun-microkernel"));
console.log(`entropy: subtle sha256=${Buffer.from(subtle).toString("hex")}`);

let previous = performance.now();
let monotonic = true;
for (let i = 0; i < 200_000; i++) {
  const now = performance.now();
  if (now < previous) monotonic = false;
  previous = now;
}
const wallStart = Date.now();
const monoStart = performance.now();
await Bun.sleep(50);
const wall = Date.now() - wallStart;
const mono = performance.now() - monoStart;
console.log(`clock: performance.now monotonic=${monotonic}`);
console.log(`clock: sleep(50) wall in [45,1000)=${wall >= 45 && wall < 1000} mono in [45,1000)=${mono >= 45 && mono < 1000}`);
console.log(`clock: date after 2026-01-01=${wallStart > Date.parse("2026-01-01T00:00:00Z")}`);
