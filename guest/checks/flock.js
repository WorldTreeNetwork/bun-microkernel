import { openSync } from "node:fs";
import { dlopen, read } from "bun:ffi";

const { flock, __errno_location } = dlopen("libc.so.6", {
  flock: { args: ["i32", "i32"], returns: "i32" },
  __errno_location: { args: [], returns: "ptr" },
}).symbols;
const errno = __errno_location();
const exclusiveNonblocking = 2 | 4;
const unlock = 8;
const first = openSync("/tmp/flock-check", "w+");
const second = openSync("/tmp/flock-check", "r+");

if (flock(first, exclusiveNonblocking) !== 0) throw Error("first lock failed");
if (flock(second, exclusiveNonblocking) === 0) throw Error("second exclusive lock granted");
const error = read.i32(errno);
if (error !== 11) throw Error(`expected EWOULDBLOCK, got errno ${error}`);
if (flock(first, unlock) !== 0) throw Error("unlock failed");
if (flock(second, exclusiveNonblocking) !== 0) throw Error("lock after release failed");
console.log("flock: contended then acquired");
