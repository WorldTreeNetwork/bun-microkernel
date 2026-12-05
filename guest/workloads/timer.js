// Timers, microtasks and an awaited sleep must run in the usual order.
const order = [];
setTimeout(() => order.push("timeout-20"), 20);
setTimeout(() => order.push("timeout-5"), 5);
queueMicrotask(() => order.push("microtask"));
order.push("sync");
await Bun.sleep(60);
console.log(`timer: ${order.join(",")}`);
