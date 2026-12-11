# Bun on the Nanos unikernel

An experiment: the same Bun binary and the same programs as the Linux guest, on a patched [Nanos](https://github.com/nanovms/nanos) kernel under Cloud Hypervisor. Started December 10, 2026. Background and the reasons this was expected to be hard are in [docs/research/unikernel](../../docs/research/unikernel/README.md).

## Production qualification

The [December 11 qualification report](production.md) covers the current minimal Linux comparison, HTTP and TLS, DNS, forced stop and fresh restart, guest memory pressure, and concurrent launches. The paired gate still rejects promotion.

## Original timing result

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
| `main`, `entropy`, `env`, `exit3`, `fileio`, `kill`, `linger`, `memtouch`, `timer` | Same lines on both, including the `init` and `exit` or `signal` lines |
| `fstree` | Different, by construction: see below |

`fstree` lists every file with its mode, owner, size and SHA-256. On Nanos:

- **Same:** every file present in both images has the same type, size and digest.
- **Missing, on purpose:** `/init`, `/bin/mjolnir-boot-agent` and `/etc/resolv.conf`. Nanos has no PID 1 and no second process.
- **Different:** permission bits. Nanos reports `700` or `500` for everything; the Linux image has `755` and `644`.

This is ten programs run once each, last on December 11 against the Linux guest on the minimal kernel. It is not the repo's Lean console check and not a proof.

## Against the feature table

[kernel/features.toml](../../kernel/features.toml) says what the Linux guest can do. Its kernel mutation checks cover the Linux launcher. The shared behavior checks below exercise both launchers. On December 10 each feature was tried on Nanos with one-off probe programs added to a copy of the image. The original one-off probes were not retained.

| Feature | On Nanos | How it was checked |
| --- | --- | --- |
| `serial-console`, `pvh-boot`, `pmem-root` | Works. The root is Nanos's own file system, not ext4 with DAX | Every corpus boot |
| `platform` | Power-off works. `panic=1` and `reboot=k` have no equivalent here | Every corpus boot |
| `cpus` | Works with two vCPUs: Bun reports two, and two busy workers took 164 ms against 137 ms for one (741 against 507 ms on one vCPU) | One boot each |
| `vsock` | The socket works: a program connected to host port 5100 and read the host's bytes. `MJ_ENV=vsock` and the boot agent are still missing | One boot |
| `network` | Works with a static address: a `fetch` to the host over a TAP device returned 200. The address comes from `ipaddr=`, `netmask=` and `gateway=` words, not `ip=`. The launcher has no DNS option; Bun reported `127.0.0.1`. A later test image with `/etc/resolv.conf` resolved the fixture hostname | One boot |
| `initramfs-root` | No equivalent | |
| `hardening` | Stack protector, SMEP and kernel address randomisation. No page-table isolation or speculation mitigations were found | Source reading only |
| `speed`, `diagnostics` | Not compared | |

For `program-abi`, the same probe ran on both guests:

| | Linux guest | Nanos |
| --- | --- | --- |
| `io_uring_setup`, `inotify_init1`, `signalfd4`, `timerfd_create`, `eventfd2`, `epoll_create1`, `fadvise64` | ok | ok |
| `membarrier`, `rseq`, `memfd_create`, `name_to_handle_at` | present | `ENOSYS` |
| `pkey_alloc` | `EINVAL` | `ENOSYS` |
| `flock`, second exclusive lock on one file | refused | granted on December 10; refused with patch 0008 |
| `madvise(0, 0, MADV_DONTNEED)` | ok | `ENOMEM` |
| `/proc/cpuinfo`, `/proc/sys/kernel/random/uuid` | present | missing |
| `/proc/self/maps`, `/proc/meminfo`, `/sys/devices/system/cpu/online`, `/dev/urandom`, `/dev/null` | present | present |

`os.networkInterfaces()` on Nanos also returned IPv4 interface names with a stray trailing character.

The probes found a kernel hang in patch 0006, now fixed: opening a file by a relative path resolved the directory while the file system lock was held. It hung every boot of a script larger than 4 KiB and none of a smaller one; every corpus script is smaller.

### Repeatable launcher checks

After rebuilding the patched kernel with `sh unikernel/nanos/build-kernel.sh` and both images with `sh scripts/build.sh` and `sh unikernel/nanos/build-image.sh`,
run `python3 scripts/test-features.py --behaviors both`. Select `linux` or `nanos` to run one guest.
The table's `behaviors` entries name the checks each feature participates in. Each boot must
produce the specified program marker and exit or signal report, and the hypervisor must exit
successfully within 15 seconds. Serial logs are kept under `out/feature-behaviors/`.

| Launcher check | Linux | Nanos |
| --- | --- | --- |
| Select a script over 4 KiB by relative path on the PVH command line | Pass | Pass |
| Report exit 3 and power off | Pass | Pass |
| Report SIGKILL and power off | Pass | Pass |
| Refuse a competing exclusive file lock with EWOULDBLOCK, then grant it after release | Pass | Pass |

Both guests passed all four boots on December 11. The lock check also exercises shared locks,
conversion, ownership across `dup`, and a worker acquiring a blocking lock after the last owner
descriptor closes. It passed another 20 Nanos boots with two vCPUs.

## What had to change in Nanos

Eight patches against Nanos commit `70f021e`, in [patches](patches). None has been sent upstream.

| Patch | Why |
| --- | --- |
| 0001 PVH entry sets its stack first | The entry code called a function before setting a stack pointer. Cloud Hypervisor v53 gives none, so the first instruction faulted. |
| 0002 ACPI power-down on reduced hardware | Nanos chose the legacy power-down register, which Cloud Hypervisor does not have. The VM never exited. |
| 0003 virtio-pmem storage driver | New. Serves disk requests by copying from the host-mapped image, with no VM exit per request. |
| 0004 Read-ahead size as a build option | With no I/O latency to hide, Nanos's 128 KB read-ahead only added copies: hello 72–83 ms with it, 40–45 ms without. |
| 0005 Kernel command line under PVH | Nanos ignored the command line on this boot path. The launcher uses it to pick the program. |
| 0006 `/proc/self/fd/<n>` | Bun resolves an opened script's path through it. Without it Bun fell back to its `bun run` path and changed its own environment. |
| 0007 Exit report lines | Prints `bun-microkernel: init` and `exit N` or `signal N`, which PID 1 prints on Linux. |
| 0008 Advisory file locks | The original `flock` handler always returned success. Regular files and directories now support shared and exclusive locks owned by the open file description. |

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
- **Network integration.** HTTP, TLS and DNS were exercised on an isolated IPv4 TAP. The normal launcher still needs network and resolver configuration. IPv6 traffic and production routing remain untested.
- **Writes are not durable.** The pmem driver acknowledges flush requests without sending them. That is correct only while the image is attached with `discard_writes=on`.
- **`/proc/self/fd` paths are not canonical.** They are the path the program opened, with any symbolic links and `..` left in.
- **CPU coverage.** Lock contention and the HTTP service ran on two vCPUs. The corpus and paired boot timings used one.
- **The image is not reproducible.** Two builds of the same inputs give different digests.
- **Application coverage.** File watching and the production job itself remain untested. Nanos supports one process. HTTP serving, outbound TLS and a worker blocked on a file lock have dedicated probes.
- **Every Bun or Nanos upgrade needs the corpus re-run.**

## A measurement trap

Early timings showed Bun starting in 130–200 ms on Nanos. The cause was the timing script, which copied the image before each boot. On this host's file system the copy shares blocks and is not in the page cache, so every first touch of an image page was a read from the encrypted disk, about 40 µs each. Attach the same file every time and read it once first.
