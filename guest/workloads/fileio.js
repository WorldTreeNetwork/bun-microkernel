// Write, read back, rename and delete on the root filesystem and on /tmp.
import { mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";

for (const base of ["/root", "/tmp", "/"]) {
  const dir = `${base}/fileio`.replace("//", "/");
  mkdirSync(dir);
  const data = Buffer.alloc(1 << 20, 7);
  writeFileSync(`${dir}/a.bin`, data);
  renameSync(`${dir}/a.bin`, `${dir}/b.bin`);
  const back = readFileSync(`${dir}/b.bin`);
  console.log(`fileio: ${dir} entries=${readdirSync(dir)} size=${statSync(`${dir}/b.bin`).size} same=${back.equals(data)}`);
  rmSync(dir, { recursive: true });
}
console.log(`fileio: passwd=${JSON.stringify(readFileSync("/etc/passwd", "utf8"))}`);
