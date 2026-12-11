import { closeSync, openSync } from "node:fs";
import { isMainThread, parentPort, Worker, workerData } from "node:worker_threads";
import { once } from "node:events";
import { dlopen, read } from "bun:ffi";

const { flock, dup, __errno_location } = dlopen("libc.so.6", {
  flock: { args: ["i32", "i32"], returns: "i32" },
  dup: { args: ["i32"], returns: "i32" },
  __errno_location: { args: [], returns: "ptr" },
}).symbols;
const errno = __errno_location();
const shared = 1, exclusive = 2, nonblocking = 4, unlock = 8;
const path = "/tmp/flock-check";

function acquire(fd, op) {
  if (flock(fd, op) !== 0) throw Error(`flock(${fd}, ${op}) failed: errno ${read.i32(errno)}`);
}

function expectContention(fd, mode) {
  if (flock(fd, mode | nonblocking) === 0) throw Error("competing lock granted");
  const error = read.i32(errno);
  if (error !== 11) throw Error(`expected EWOULDBLOCK, got errno ${error}`);
}

if (isMainThread) {
  const first = openSync(path, "w+");
  const second = openSync(path, "r+");
  acquire(first, exclusive | nonblocking);
  expectContention(second, exclusive);
  acquire(first, unlock);
  acquire(second, exclusive | nonblocking);

  // Downgrade, share with an independent open, and fail an upgrade.
  acquire(second, shared | nonblocking);
  acquire(first, shared | nonblocking);
  expectContention(first, exclusive);
  acquire(second, exclusive | nonblocking);

  // A duplicate keeps the lock until the last descriptor closes.
  const copy = dup(second);
  if (copy < 0) throw Error("dup failed");
  closeSync(second);
  expectContention(first, shared);
  const worker = new Worker(import.meta.path, { workerData: path });
  const finished = once(worker, "exit");
  const [message] = await once(worker, "message");
  if (message !== "contended") throw Error("worker missed contention");
  await Bun.sleep(30);
  closeSync(copy);
  const [code] = await finished;
  if (code !== 0) throw Error(`lock waiter exited ${code}`);
  acquire(first, exclusive | nonblocking);
  closeSync(first);
  console.log("flock: contended then acquired");
} else {
  const fd = openSync(workerData, "r+");
  expectContention(fd, exclusive);
  parentPort.postMessage("contended");
  acquire(fd, exclusive);
  closeSync(fd);
}
