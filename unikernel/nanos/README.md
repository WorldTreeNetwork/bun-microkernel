# Bun on the Nanos unikernel

An experiment: the same Bun binary and the same programs as the Linux guest, on a patched [Nanos](https://github.com/nanovms/nanos) kernel under Cloud Hypervisor. Started December 10, 2026. Background and the reasons this was expected to be hard are in [docs/research/unikernel](../../docs/research/unikernel/README.md).

## Result

Measured December 10, 2026 on the README's host (AMD Ryzen 5 5500U, Cloud Hypervisor v53.0, one vCPU, 512 MiB, Bun 1.4.5). The reference is the Linux guest with no boot agent device, because the Nanos guest has no agent. The gate was written before the recorded run: 14 of 18 wins, at least 25% faster, no more than 5% regression in exit time or hypervisor memory.

| Measure | Linux guest | Nanos guest | Change |
| --- | --- | --- | --- |
| Launch to Bun hello | 98.3 ms | 48.3 ms (range 41–78) | 51% sooner, 18 of 18 pairs, noise floor 6.9% |
| Launch to hypervisor exit | 127.2 ms | 72.2 ms | 43% sooner |
| Hypervisor peak memory | 100.7 MiB | 125.1 MiB | 24% more |
| Kernel file | 36 MB | 1.8 MB | |

**The gate rejected the candidate on the memory guard.** The speed result passed; the memory result did not. Samples: [benchmarks/nanos-vs-linux.txt](../../benchmarks/nanos-vs-linux.txt).

The extra memory was not investigated. The likely cause is that Nanos copies each file page it reads from the image into its own page cache, where the Linux guest maps the image's pages directly.

## Behaviour

[compare-corpus.py](compare-corpus.py) boots every program on both guests and compares the lines each printed, with kernel records dropped.

| Program | Result |
| --- | --- |
| `main`, `entropy`, `env`, `exit3`, `fileio`, `kill`, `linger`, `timer` | Same lines on both, including the `init` and `exit` or `signal` lines |
| `fstree` | Different, by construction: see below |

`fstree` lists every file with its mode, owner, size and SHA-256. On Nanos:

- **Same:** every file present in both images has the same type, size and digest.
- **Missing, on purpose:** `/init`, `/bin/mjolnir-boot-agent` and `/etc/resolv.conf`. Nanos has no PID 1 and no second process.
- **Different:** permission bits. Nanos reports `700` or `500` for everything; the Linux image has `755` and `644`.

This is nine programs run once each. It is not the repo's Lean console check and not a proof.

## What had to change in Nanos

Seven patches against Nanos commit `70f021e`, in [patches](patches). None has been sent upstream.

| Patch | Why |
| --- | --- |
| 0001 PVH entry sets its stack first | The entry code called a function before setting a stack pointer. Cloud Hypervisor v53 gives none, so the first instruction faulted. |
| 0002 ACPI power-down on reduced hardware | Nanos chose the legacy power-down register, which Cloud Hypervisor does not have. The VM never exited. |
| 0003 virtio-pmem storage driver | New. Serves disk requests by copying from the host-mapped image, with no VM exit per request. |
| 0004 Read-ahead size as a build option | With no I/O latency to hide, Nanos's 128 KB read-ahead only added copies: hello 72–83 ms with it, 40–45 ms without. |
| 0005 Kernel command line under PVH | Nanos ignored the command line on this boot path. The launcher uses it to pick the program. |
| 0006 `/proc/self/fd/<n>` | Bun resolves an opened script's path through it. Without it Bun fell back to its `bun run` path and changed its own environment. |
| 0007 Exit report lines | Prints `bun-microkernel: init` and `exit N` or `signal N`, which PID 1 prints on Linux. |

Bun itself is unmodified.

## Build and run

```sh
sh unikernel/nanos/build-kernel.sh    # fetches Nanos, applies patches, builds; builds nasm if missing
sh unikernel/nanos/build-image.sh     # out/nanos/bun.img, from the host's bun and glibc
SERIAL=tty sh unikernel/nanos/boot.sh
SERIAL=tty APP=/app/workloads/timer.js sh unikernel/nanos/boot.sh
python3 unikernel/nanos/compare-corpus.py
python3 scripts/bench-boot.py --variant linux AGENT_VSOCK= --variant nanos LAUNCHER=unikernel/nanos/boot.sh
```

## Not done

- **No boot agent.** Readiness ping, entropy reseed after a snapshot restore, wall-clock set and the generation ID have no equivalent. Do not snapshot or clone this guest.
- **No environment over vsock.** The environment is fixed in the image, plus whatever the launcher puts on the kernel command line.
- **No network test.** Nanos has a network stack and a virtio-net driver; neither was exercised. `env` resolved `localhost` only.
- **Writes are not durable.** The pmem driver acknowledges flush requests without sending them. That is correct only while the image is attached with `discard_writes=on`.
- **`/proc/self/fd` paths are not canonical.** They are the path the program opened, with any symbolic links and `..` left in.
- **One vCPU only was tried.**
- **The image is not reproducible.** Two builds of the same inputs give different digests.
- **Workloads beyond the corpus are untested**: HTTP serving, outbound TLS, child processes (impossible here), file watching, worker threads.
- **Every Bun or Nanos upgrade needs the corpus re-run.**

## A measurement trap

Early timings showed Bun starting in 130–200 ms on Nanos. The cause was the timing script, which copied the image before each boot. On this host's file system the copy shares blocks and is not in the page cache, so every first touch of an image page was a read from the encrypted disk, about 40 µs each. Attach the same file every time and read it once first.
