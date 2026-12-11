import { existsSync, writeFileSync } from "node:fs";
import { Resolver } from "node:dns/promises";
import { getServers } from "node:dns";

const marker = "/tmp/previous-service";
if (existsSync(marker)) throw Error("write survived a fresh boot");
writeFileSync(marker, "running");
console.log("resolver", JSON.stringify(getServers()));

const url = "https://192.0.2.1:8443/";
try {
  await fetch(url, { signal: AbortSignal.timeout(3000) });
  throw Error("untrusted certificate accepted");
} catch (error) {
  if (!String(error.code).includes("SELF_SIGNED")) throw error;
}
const ca = await Bun.file("/app/checks/service-ca.pem").text();
const response = await fetch(url, { tls: { ca }, signal: AbortSignal.timeout(3000) });
if (response.status !== 200 || await response.text() !== "tls fixture") throw Error("TLS response");

const hostname = "service.test";
const resolver = new Resolver({ timeout: 1000, tries: 1 });
resolver.setServers(["192.0.2.1"]);
const addresses = await resolver.resolve4(hostname);
if (!addresses.includes("192.0.2.1")) throw Error("DNS fixture returned wrong address");
try {
  const named = await fetch(`https://${hostname}:8443/`, { tls: { ca }, signal: AbortSignal.timeout(3000) });
  if (named.status !== 200 || await named.text() !== "tls fixture") throw Error("named TLS response");
  console.log("default hostname fetch passed");
} catch (error) {
  console.log("default hostname fetch failed", error.name, error.code);
}

Bun.serve({
  hostname: "0.0.0.0",
  port: 8080,
  async fetch(request) {
    if (new URL(request.url).pathname === "/stop") {
      setTimeout(() => process.exit(0), 100);
      return new Response("stopping");
    }
    return new Response(await request.arrayBuffer());
  },
});
console.log("service ready");
