// Print the environment and resolver state, for checking /init's MJ_ENV=vsock handoff
// and DNS setup. Values are printed as JSON so newlines stay visible.
import dns from "node:dns";
const env = Object.keys(process.env).sort().map((k) => [k, process.env[k]]);
console.log("bun-microkernel: env " + JSON.stringify(env));
console.log("bun-microkernel: dns " + JSON.stringify(dns.getServers()));
const { address } = await dns.promises.lookup("localhost", { family: 4 });
console.log("bun-microkernel: localhost " + address);
