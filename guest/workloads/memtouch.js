// Touch 192 MiB of fresh memory a page at a time, then read it back. The result is
// deterministic; the time it takes shows how fast the host backs guest memory.
const PAGE = 4096;
const chunks = [];
for (let i = 0; i < 48; i++) {
  const chunk = new Uint8Array(4 << 20);
  for (let j = 0; j < chunk.length; j += PAGE) chunk[j] = (i + j / PAGE) & 255;
  chunks.push(chunk);
}
let sum = 0;
let bytes = 0;
for (const chunk of chunks) {
  bytes += chunk.length;
  for (let j = 0; j < chunk.length; j += PAGE) sum += chunk[j];
}
console.log(`memtouch: chunks=${chunks.length} bytes=${bytes} sum=${sum}`);
