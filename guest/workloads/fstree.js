// Print every file the guest can see outside the kernel's own mounts:
// type, permission bits, owner, and a SHA-256 of the contents or link target.
import { lstatSync, readFileSync, readdirSync, readlinkSync } from "node:fs";

const skip = new Set(["/proc", "/sys", "/dev", "/tmp"]);
let count = 0;
function walk(dir) {
  for (const name of readdirSync(dir).sort()) {
    const path = dir === "/" ? `/${name}` : `${dir}/${name}`;
    if (skip.has(path)) continue;
    const st = lstatSync(path);
    const head = `${(st.mode & 0o7777).toString(8)} ${st.uid}:${st.gid}`;
    count++;
    if (st.isDirectory()) {
      console.log(`fstree: d ${head} ${path}`);
      walk(path);
    } else if (st.isSymbolicLink()) {
      console.log(`fstree: l ${head} ${path} -> ${readlinkSync(path)}`);
    } else if (st.isFile()) {
      const sum = new Bun.CryptoHasher("sha256").update(readFileSync(path)).digest("hex");
      console.log(`fstree: f ${head} ${path} ${st.size} ${sum}`);
    } else {
      console.log(`fstree: ? ${head} ${path}`);
    }
  }
}
walk("/");
console.log(`fstree: ${count} entries`);
