# bun-microkernel

Run a Bun program in a one-vCPU Linux guest on a Mjolnir host. The launcher starts Cloud Hypervisor directly with Mjolnir’s PVH kernel. The guest carries Mjolnir's boot agent, so Mjolnir can check it is ready, reseed its random generator and set its clock. Mjolnir's `mj spawn` workflow still expects a virtiofs root, though, while this guest boots from its own small root image and runs Bun as its only workload. Use `scripts/boot.sh` to launch it.

## Current numbers

**75 ms from launching the hypervisor to Bun's first line of output**, measured on December 9, 2026 with the default launcher and the [guest kernel built by this repository](#guest-kernel). The figures are medians from the [recorded run](benchmarks/minimal-kernel.json) on an AMD Ryzen 5 5500U with Cloud Hypervisor v53.0, one vCPU, 512 MiB of guest RAM, and Bun 1.4.5.

| Measure | Value |
| --- | --- |
| Launch to Bun hello | 75 ms (range 70–119 over 18 boots) |
| Launch to hypervisor exit | 106 ms |
| Hypervisor peak memory | 82 MiB |
| Guest kernel | 15.8 MiB file, 14.1 MiB in guest memory |
| Guest memory left at boot | 486.5 of 512 MiB |
| Root image on disk | 111 MiB (512 MiB sparse file) |

A 5-boot profile from the same run splits the time before the hello like this:

| Phase | Time |
| --- | --- |
| Launch to kernel entry | 18 ms |
| Kernel entry to PID 1 | 47 ms |
| PID 1 to Bun hello | 10 ms |

Each change to the launcher default passed a paired gate against the default before it:

| Change | Launch to Bun hello | Paired result | Evidence |
| --- | --- | --- | --- |
| Raw cpio in place of gzip | 1,458 → 864 ms | 8 of 8 wins | [samples](benchmarks/mjolnir-initramfs.txt) |
| [Quiet kernel console](#quiet-kernel-console) | 931 → 544 ms | 16 of 16 wins, 41% | [report](benchmarks/mjolnir-quiet-console.json) |
| [Root on persistent memory](#root-on-persistent-memory) | 195 → 136 ms | 18 of 18 wins, 30% | [report](benchmarks/mjolnir-pmem-root.json) |
| [Skip unused kernel initcalls](#skipped-kernel-initcalls) | 137 → 109 ms | 18 of 18 wins, 21% | [report](benchmarks/mjolnir-initcall-trim.json) |
| [Mjolnir boot agent](#mjolnir-boot-agent) (a cost, not a gain) | 166 → 183 ms | 9.7% slower, limit 10% | [report](benchmarks/mjolnir-guest-agent.json), [recheck](benchmarks/recheck-3/guest-agent.json) |
| [Guest kernel built for this guest](#guest-kernel) | 111 → 75 ms | 17 of 18 wins, 31% | [report](benchmarks/minimal-kernel.json) |

Two later candidates, [guest RAM without huge pages](#guest-ram-without-huge-pages-rejected) and [skipping the kernel's crypto self-tests](#kernel-crypto-self-tests-rejected), were rejected and the default kept. Each row compares two configurations within one run. Host speed varied a lot between runs, so the rows do not chain into one total. After each promotion, the earlier comparisons were re-run against the new default and every decision held ([after pmem root](benchmarks/recheck), [after initcall trim](benchmarks/recheck-2)).

To measure the current default on your host after building:

```sh
python3 scripts/bench-boot.py --profile --variant pmem ROOT_MODE=pmem
```

## Run the included example

On the x86-64 Mjolnir host, you need access to `/dev/kvm`, the [guest kernel](#guest-kernel) from `sh scripts/build-kernel.sh`, and Cloud Hypervisor at `/usr/local/bin/cloud-hypervisor`. Building the image requires `bun`, `musl-gcc`, `python3`, `gzip`, e2fsprogs (`mke2fs`, `debugfs`), and `unshare` with unprivileged user namespaces. The build expects the host’s glibc libraries under `/usr/lib` and its loader at `/usr/lib64/ld-linux-x86-64.so.2`. Building the boot agent needs the Mjolnir source next to this repository (or at `MJOLNIR_SRC`) and Rust with the `x86_64-unknown-linux-musl` target.

From the repository root, build the kernel, the agent and the image, boot it, and read the guest output:

```sh
sh scripts/build-kernel.sh
sh scripts/build-agent.sh
sh scripts/build.sh
sh scripts/boot.sh
tail -n 20 out/serial.log
```

Look for `bun-microkernel: hello sum=10` followed by the Bun version, then `bun-microkernel: exit 0`. For an automated smoke test of the included example, run `sh scripts/check.sh` after building. It checks the [feature table](#feature-table), boots the image, checks the default serial log for the hello and success markers, and prints `ok`.

## Run your own program

1. Put your program in [guest/main.js](guest/main.js). The build copies this one application file into the guest as `/app/main.js`. If your program imports other JavaScript files or packages, bundle them into the entry file first. Include any files it reads at runtime in the image by updating [scripts/build.sh](scripts/build.sh).
2. Run `sh scripts/build.sh` after each change. It recreates `out/rootfs` with Bun, its runtime libraries, the program, and a static `/init`, then packs that tree as the ext4 root image `out/rootfs.ext4` and as `out/initramfs.cpio` with a gzip copy.
3. Run `sh scripts/boot.sh`. You can boot the same image repeatedly. Each boot starts with a fresh guest filesystem and replaces the serial log. The guest can write anywhere on its root; those writes stay in host memory and never reach the image file.

Inside the guest, [PID 1](guest/init.c) mounts the runtime filesystems, writes `/etc/resolv.conf` if the kernel configured DNS, starts Mjolnir's boot agent if the VM has a vsock device, and starts `/bin/bun /app/main.js` (with the host's environment when `MJ_ENV=vsock` is set; see [Environment, DNS and hosts](#environment-dns-and-hosts)). The agent logs to `/tmp/mjolnir-boot-agent.log` inside the guest, so the serial log holds only your program's output. Standard output and standard error go to the serial log. When Bun finishes, PID 1 records `bun-microkernel: exit <code>` or `bun-microkernel: signal <number>` and powers off the VM. Use that line to determine your program’s result. The launcher’s shell exit status belongs to Cloud Hypervisor.

## Environment, DNS and hosts

**Environment from the host.** With `MJ_ENV=vsock` on the kernel command line, the child of PID 1 that runs Bun first connects to the host (vsock CID 2, port 5100) and reads one environment frame. It then starts Bun with exactly `PATH=/bin`, `HOME=/root`, `BUN_APP` (from the command line, default `/app/main.js`) and the frame's pairs. A `HOME` pair replaces the default. Nothing else from the kernel command line reaches Bun, including `MJ_ENV` itself and `TMPDIR`. This is how Mjolnir delivers secrets without putting them on the command line, where any process in the guest could read them from `/proc/cmdline`.

The frame, all integers big-endian:

| Field | Size | Value |
| --- | --- | --- |
| magic | 4 | ASCII `MJE1` |
| body length | u32 | 2–65536, counts everything after this field |
| pair count | u16 | 0–128 (part of the body) |
| per pair | u16, u32, bytes | key length, value length, key, value |

The empty map is exactly `4d 4a 45 31 00 00 00 02 00 00`. Keys match `[A-Za-z_][A-Za-z0-9_]*`, are 1–128 bytes and distinct. `BUN_APP`, `PATH`, `LD_PRELOAD`, `LD_LIBRARY_PATH`, `LD_AUDIT` and `MJ_ENV` are refused. Values are strict UTF-8 (no overlong forms, surrogates or code points above U+10FFFF) without NUL. They may be empty and may contain newlines and `=`, which Bun sees verbatim. The host must close the connection after the frame: bytes after it are refused.

The whole exchange, from connect to the end of the stream, has one 5-second deadline. The child validates the entire frame before using any of it. On any failure (no listener, timeout, a short, trailing, oversized or malformed frame, a duplicate or reserved key, an invalid value, or any `MJ_ENV` value other than `vsock`) it prints `bun-microkernel: env: <reason>` with no values and exits with status 78 before Bun runs. PID 1 then reports `bun-microkernel: exit 78` and powers off. Without `MJ_ENV`, Bun gets the environment it always did: PID 1's environment, which the kernel builds from unknown `NAME=value` command-line words, plus `HOME`, `PATH` and `TMPDIR`.

The parser is [guest/envframe.h](guest/envframe.h). `sh scripts/test-envframe.sh` runs its unit tests on the host, with the system compiler under AddressSanitizer and again under musl. `python3 scripts/check-env.py` boots the image and plays the host side for good and bad frames, a missing listener and a silent one; `--net` adds the DNS check below and needs `sudo -n` for the TAP device.

**DNS.** Before starting Bun, PID 1 copies `/proc/net/pnp` to `/etc/resolv.conf` when that file exists, which is when the kernel's `ip=` option configured the network. The kernel writes the DNS servers from the `ip=` word there (for example `ip=<guest>::<gateway>:<netmask>::eth0:off:8.8.8.8:1.1.1.1`). `/etc/resolv.conf` is always written as a regular file, after removing whatever was there, never as a symlink. The image ships `/etc/hosts` with `localhost` for `127.0.0.1` and `::1`, so `dns.lookup("localhost")` works without a network.

## What the host must provide

The guest is deliberately minimal. It has no network and no shell, and it never repairs its own state after a snapshot. Anything it needs to run correctly beyond a one-shot boot is the host's job, and the host is meant to be Mjolnir. The guest carries Mjolnir's boot agent, but the agent only acts when the host sends it a request. `scripts/boot.sh` attaches the vsock device the agent listens on and sends nothing. It provides **none** of the rows marked "Mjolnir host" or "driven by Mjolnir". Runs started with `scripts/boot.sh` are correct only as fresh, one-shot boots that are never snapshotted.

| Need | Who provides it | Without it |
| --- | --- | --- |
| Hardware virtualization (KVM) | Host kernel; Mjolnir manages the VMs | The guest has no KVM of its own (`svm_init` and `vmx_init` are skipped), so it cannot run nested VMs. |
| Random seed at boot | The guest kernel, from the CPU's RDRAND and RDSEED | Nothing is missing on a cold boot. The generator is ready about 4 ms into boot. |
| Fresh randomness after a snapshot restore | Guest agent, driven by Mjolnir: `reseed_entropy` credits 32 host bytes through `RNDADDENTROPY` before Mjolnir exposes the VM | Every copy restored from one snapshot shares the kernel's generator state and produces the same keys, nonces and UUIDs. The reseed does not reach Bun's own userspace generators, which keep their state either way. |
| Correct wall clock after a snapshot restore | Guest agent, driven by Mjolnir: `set_wall_time` | `Date.now()` resumes at the time the snapshot was taken. |
| Detecting a restore from inside the guest | Guest agent: `get_vmgenid` reads the VM generation ID, which the hypervisor changes on each restore | Not available with the current kernel. `/var/lib/mjolnir/vmlinux-ch` lacks the sysfs file Mjolnir's kernel build adds, so the agent answers `vmgenid sysfs missing`. |
| Ongoing host entropy | Cloud Hypervisor's virtio-rng device | Not used. The guest skips `virtio_rng`, and the kernel generator does not need it after its boot seed. |
| Fast vCPU start | Mjolnir host: keep one process holding a Linux core-scheduling cookie, so the kernel's core-scheduling switch stays on | The first VM on an idle host spends about 12 ms switching core scheduling on before its vCPU runs. Isolation is unaffected. Do not turn core scheduling off: SMT is on, and the guest would lose its protection against cross-hyperthread side channels. |
| Readiness and liveness | Guest agent, driven by Mjolnir: `ping` on vsock port 5000 answers `"agent": "boot"` | Only the serial log and the `bun-microkernel: exit` line report state. |
| Exec and console | Not provided | The boot agent accepts `pty_open`, but the image has no shell to run. Use the serial log. |

Mjolnir cannot launch this guest yet. It still needs three changes:
- a launch profile with a pmem root, this kernel command line and the skipped initcalls (it currently requires a virtio-fs root);
- treating a `"boot"` ping answer as final, where today it waits for the full agent;
- holding the core-scheduling cookie.

Until those are in place, do not snapshot or clone these VMs.

## Configuration

Set overrides on the command that uses them. For example, `MEMORY=1G sh scripts/boot.sh` runs the existing image with 1 GiB of guest RAM.

| Command | Variable | Default | Purpose |
| --- | --- | --- | --- |
| Build | `BUN` | `bun` on the host PATH | Bun executable to package |
| Build | `AGENT` | `out/mjolnir-boot-agent` | Boot agent to include as `/bin/mjolnir-boot-agent`; set it empty to build without one |
| Build agent | `MJOLNIR_SRC` | `../mjolnir` | Mjolnir source tree that [scripts/build-agent.sh](scripts/build-agent.sh) builds the agent from |
| Build kernel | `KERNEL_BRANCH` | `ch-6.12.8` | Branch of Cloud Hypervisor's Linux tree that [scripts/build-kernel.sh](scripts/build-kernel.sh) clones into `out/kernel/linux` |
| Boot | `KERNEL` | `out/kernel/vmlinux-min` | PVH kernel. `KERNEL=/var/lib/mjolnir/vmlinux-ch` boots Mjolnir's general-purpose kernel |
| Boot | `CLOUD_HYPERVISOR` | `/usr/local/bin/cloud-hypervisor` | Hypervisor executable |
| Boot | `MEMORY` | `512M` | Guest RAM |
| Boot | `CPUS` | `1` | Virtual CPUs, at most 64 |
| Build | `ROOTFS_SIZE` | `512M` | Size of the ext4 root filesystem (the file is sparse) |
| Boot | `INITCALL_BLACKLIST` | from [scripts/defaults.sh](scripts/defaults.sh) | Kernel initcalls to skip, comma-separated; set it empty to skip none. The default names the one that exists in the default kernel |
| Boot | `GUEST_THP` | `on`, from [scripts/defaults.sh](scripts/defaults.sh) | Whether the hypervisor asks the host for transparent huge pages for guest RAM; see [Guest RAM without huge pages](#guest-ram-without-huge-pages-rejected) |
| Boot | `CMDLINE_EXTRA` | empty, from [scripts/defaults.sh](scripts/defaults.sh) | Extra kernel command-line words, added after the default or `CMDLINE` and checked against the [feature table](#feature-table); see [Kernel crypto self-tests](#kernel-crypto-self-tests-rejected) |
| Boot | `ROOT_MODE` | `pmem`, from [scripts/defaults.sh](scripts/defaults.sh) | `pmem` maps the ext4 image as the root; `initramfs` unpacks the cpio archive |
| Boot | `ROOTFS` | `out/rootfs.ext4` | Root image for `pmem` |
| Boot | `INITRAMFS` | `out/initramfs.cpio` | Archive for `initramfs` (falls back to gzip for older builds) |
| Boot | `AGENT_VSOCK` | `out/agent.vsock`, from [scripts/defaults.sh](scripts/defaults.sh) | Host Unix socket for the agent's vsock device; set it empty to attach no device, and the guest then does not start the agent |
| Boot | `AGENT_CID` | `3` | Guest vsock context ID |
| Boot | `APP` | `/app/main.js` | Program in the image to run, e.g. `/app/workloads/timer.js` |
| Boot | `SERIAL` | `out/serial.log` | Guest console output file |
| Boot | `CMDLINE` | depends on `ROOT_MODE`; generated into [scripts/features.sh](scripts/features.sh) | Kernel command line, checked against the [feature table](#feature-table) |
| Boot | `FEATURE_OVERRIDE` | unset | Set to `1` to boot a command line or device set the feature table refuses |
| Check | `TIMEOUT` | `20` | Maximum seconds for the example boot |

## Guest kernel

`sh scripts/build-kernel.sh` builds the kernel the launcher boots by default. It clones Cloud Hypervisor's Linux branch (6.12.8, the source Mjolnir's kernel is built from) and turns on only the 116 options listed in [kernel/bun-guest.config](kernel/bun-guest.config), which is generated from the [feature table](#feature-table). Every other option that has a prompt is off. The build takes about three minutes on 12 threads and needs `gcc`, `make`, `flex`, `bison`, `bc` and libelf.

| | Mjolnir's kernel | This kernel |
| --- | --- | --- |
| File | 34.5 MiB | 15.8 MiB |
| Guest memory the kernel image covers | 34.2 MiB | 14.1 MiB |
| Guest memory available at boot (of 512 MiB) | 465.7 MiB | 486.5 MiB |
| Launch to Bun hello | 111 ms | 75 ms |
| Launch to hypervisor exit | 139 ms | 106 ms |
| Hypervisor peak memory | 104 MiB | 82 MiB |
| Program touching 192 MiB, launch to exit | 323 ms | 241 ms |

In the [December 9 run](benchmarks/minimal-kernel.json) the new kernel reached the Bun hello sooner in 17 of 18 paired boots, a median paired improvement of 31% against a noise floor of 10.4%. The gate was 14 of 18 wins, at least 10% improvement, and no more than 5% regression in exit time, hypervisor memory, or the memory-touching program. It was not blind: it was written after exploratory boots had shown the kernel reaching power-off at about 80 ms by its own clock against 225 ms.

**What is in it.** PVH boot under KVM, SMP, ACPI, PCI, the serial console, ext4 with DAX on virtio-pmem, an uncompressed initramfs, TCP/IP (IPv4 and IPv6) with `ip=` configuration, virtio-net, vsock, tmpfs, proc, sysfs, epoll, futex, io_uring, inotify and file locks. Speculation mitigations, stack protector, hardened slab freelists, fortified string functions and kernel IBT are on, as in Mjolnir's kernel.

**What is not.** Anything else Mjolnir's kernel has. The ones most likely to matter: virtio-blk, virtio-fs and FUSE, dm-crypt, the kernel crypto API beyond CRC32C, cgroups, namespaces, seccomp, BPF, System V IPC, POSIX message queues, AIO, pseudo-terminals, swap, NUMA, loadable modules, 32-bit programs, compressed initramfs images, and the VM generation ID driver. A guest that needs one of these adds a feature to the table and rebuilds, or boots with `KERNEL=/var/lib/mjolnir/vmlinux-ch`. Stack traces in a kernel panic come from the guess unwinder and can list stale frames; that saves 1.7 MiB of unwind tables. The kernel log buffer is 16 KiB.

**Evidence.** Eight programs printed the same console lines on both kernels with the same image and command line, including the SHA-256, randomness and whole-filesystem checks, and so did all 108 measured boots. Mjolnir's boot agent answered `ping`, `reseed_entropy` and `set_wall_time` over vsock on both. The 14 checks in [scripts/check-env.py](scripts/check-env.py), which cover the vsock environment handoff and `ip=` network configuration with DNS, passed identically. In that run the `ip=` check had no network device attached, although the report says it did: the check never asked for one. The feature table refused the boot and exposed this on December 10. With the device attached, the check passes on both kernels. No boot of the new kernel printed a kernel record the reference never did, and the image file was unchanged. The checker rejected a log with one changed digit, and a real boot of the new kernel with `pnpacpi=off`, which loses the program's console lines.

**Outside the evidence.** Only what those programs and checks exercise is compared. `/proc`, `/sys` and `/dev` differ by design. No test sends traffic over the network device or runs more than one vCPU. System calls for features left out now fail where they succeeded before; no corpus program uses one. The kernels were also built by different compilers (GCC 15.2 in April and 16.2 now), so the comparison is of the two files, not of the two configurations alone.

Three faults found on the way, each now a rule in the feature table:

- Without `NVDIMM_PFN` the pmem driver binds but never creates `/dev/pmem0`.
- Without `SERIAL_8250_PNP` the UART is found by the legacy probe and gets no transmit interrupts. Kernel messages still appear, but the program's output is lost. This is the mutation above.
- A build without SMP hung before the first kernel message in most quiet boots and never with the full log on. The cause was not found, and SMP stayed on.

Of the nine [skipped initcalls](#skipped-kernel-initcalls), only `param_sysfs_builtin_init` exists in this kernel, and since December 10 it is the only one the launcher passes by default. The December 9 run passed all nine to both kernels; the other eight name functions this kernel does not contain. The earlier targets in [verification](verification) were measured on Mjolnir's kernel and have not been re-run on this one.

### Feature table

[kernel/features.toml](kernel/features.toml) is the one place that says what the guest can do. Each feature lists the kernel options, the command-line words and the hypervisor device that have to agree for it to work. Three things come from it:

- `python3 scripts/features.py generate` writes the kernel fragment and the launcher's default command lines ([scripts/features.sh](scripts/features.sh)). Neither is edited by hand, and `sh scripts/check.sh` fails if either is stale.
- [scripts/boot.sh](scripts/boot.sh) checks any boot that sets `CMDLINE` or `CMDLINE_EXTRA` against the table and exits 2 with the reason when it does not fit. `FEATURE_OVERRIDE=1` boots it anyway. The default command line is not checked at boot, so the default path does not start Python.
- `sh scripts/build-kernel.sh` writes `out/kernel/vmlinux-min.features.json`: the kernel's SHA-256, source commit and configuration digest, the default command lines, and the table. A host can check its own device list and command line against that file.

The table refuses:

| Combination | Reason |
| --- | --- |
| `pnpacpi=off` or `acpi=off` | The program's console output is lost |
| Another `console=`, `root=`, `rootfstype=`, `init=`, `panic=` or `reboot=` | It replaces a word a feature sets |
| Pmem root words without a pmem device, or two roots | A boot has exactly one root |
| `ip=` without a network device, `MJ_ENV=` without a vsock device | The word needs the device |
| A device no feature drives, such as virtio-rng or virtio-blk | The kernel has no driver for it |
| More than 64 vCPUs | The kernel starts at most 64 |
| An `initcall_blacklist` name the kernel lacks (checked by `scripts/check.sh`) | The word would do nothing |

Words no feature owns, such as `cryptomgr.notests` or `BUN_APP=`, pass.

After rebuilding the guest image, run `python3 scripts/test-features.py --behaviors linux` to check exclusive file locking, launching a large script by relative path, and VM power-off after a program exits or receives SIGKILL. The default feature suite also runs these Linux checks. With both images built, `--behaviors both` runs the same checks on both launchers. [Nanos results](unikernel/nanos/README.md#repeatable-launcher-checks)

`python3 scripts/test-features.py` shows that each rule is real. For seven features it builds a kernel without one of the feature's options and runs the feature's boot check; the unchanged kernel must pass and the mutant must fail. It does the same for each forbidden word. In the [December 10 run](benchmarks/feature-table.json) all nine passed:

| Feature | Kernel built without | What fails |
| --- | --- | --- |
| Serial console | `SERIAL_8250_PNP` | The program's lines never reach the console |
| PVH boot | `PVH` | The hypervisor cannot start the kernel |
| CPUs | `SMP` | A two-vCPU boot does not bring up the second CPU |
| Pmem root | `NVDIMM_PFN` | No root device |
| Initramfs root | `BLK_DEV_INITRD` | No root |
| Network | `IP_PNP` | `ip=` leaves no DNS servers for the program |
| vsock | `VIRTIO_VSOCKETS` | The program's environment never arrives |

The same run rebuilt the kernel in an empty directory and got a byte-identical file. That needed one fix: the kernel banner counted the builds made in a directory, and the build now sets the count to 1. The check is for one host and one compiler; another GCC version will give a different file.

The table only holds couplings already known. Five features (platform, speed, hardening, diagnostics, program ABI) are option lists with no rule to break, and nothing tests that each of their options is needed.

**Re-run on December 10.** The kernel now in use differs from the one measured on December 9 by 75 bytes, from the banner change. The [re-run of the gate](benchmarks/minimal-kernel-rerun.json) on it, with only the one remaining skipped initcall, passed every behaviour stage and was rejected on timing: the candidate won 17 of 18 pairs with a 29% median improvement, but the host was busy with other work (load average 16 on 12 threads, the reference taking 323 ms where it took 111 ms the day before) and the noise floor was 36%. The December 9 numbers above remain the record; they have not been reproduced on the rebuilt file on a quiet host.

## Root on persistent memory

The default launcher gives the guest `out/rootfs.ext4` as a virtio-pmem device and mounts it as the root with DAX. Bun's pages are mapped from the host's page cache when they are first touched. The earlier default copied the whole 110 MiB archive into guest memory and had the kernel unpack it before PID 1 could start. In the recorded run's profile, skipping both cut launch to kernel entry from 61 ms to 32 ms and kernel entry to PID 1 from 133 ms to 96 ms. `ROOT_MODE=initramfs sh scripts/boot.sh` still boots that way.

In the [December 4 run](benchmarks/mjolnir-pmem-root.json), the pmem root reached the Bun hello sooner in all 18 paired boots. The median launch-to-Bun time fell from 195 ms to 136 ms, a median paired improvement of 30%. The hypervisor's peak memory fell from 307 MiB to 117 MiB, and launch-to-exit time fell 28%. The gate was 14 of 18 wins, at least 20% improvement, and no more than 5% regression in exit time or memory. It was written into the [target](verification/pmem-root.json) after exploratory boots that showed gains between 28% and 69%, and before the recorded run. In that run, booting the reference against itself gave a noise floor of 9%.

The host was much faster during this run than during the quiet-console run earlier the same day, when the same initramfs boot took about 540 ms. We did not find the cause. Compare numbers within a run, not across runs.

The equivalence evidence is the guest's own output. Each of six programs in [guest/workloads](guest/workloads) ran once on each root, and the [console checker](verification/Console.lean) found the same program lines. One program lists every file with its type, permission bits, owner, and SHA-256. Others write and delete files on the root, order timers, exit with status 3, and die by signal. All 54 benchmark boots were checked the same way. The image file's SHA-256 was unchanged after every boot. The checker rejected a log with one changed byte and a real boot of an image with one changed byte in `/etc/passwd`.

Three differences from the initramfs root are outside that evidence:

- **Space:** the root has the fixed size chosen at build time, where the initramfs root could grow until guest memory ran out.
- **Timestamps:** file times are not compared.
- **Kernel features:** the guest kernel must have ext4, DAX, and virtio-pmem built in. The Mjolnir kernel does.

Reproduce, including the promotion step that rewrites [scripts/defaults.sh](scripts/defaults.sh):

```sh
python3 verified-opt/run.py verification/pmem-root.json --attribute --promote > out/pmem-root.json
```

## Skipped kernel initcalls

On Mjolnir's kernel the launcher passed `initcall_blacklist=` to skip nine kernel initcalls for devices and features this guest never uses. The [guest kernel](#guest-kernel) contains only one of the nine, so the default list is now that one, and `sh scripts/check.sh` fails if the list names a function the kernel lacks. To boot Mjolnir's kernel with the full list, set `INITCALL_BLACKLIST` to the names in [verification/initcall_trim.py](verification/initcall_trim.py). Without them the guest has no `/dev/loop*`, `/dev/ram*`, `/dev/hwrng` or `/dev/kvm`, no NVMe support, no jitter-entropy generator in the kernel crypto API, no ACPI PM timer as a backup clocksource, and no `/sys/module/*/parameters` for built-in drivers. Randomness still comes from the kernel's CPU-seeded generator, and the clock is still the paravirtual KVM clock. If your program needs one of the skipped features, remove it from `INITCALL_BLACKLIST_DEFAULT` in [scripts/defaults.sh](scripts/defaults.sh), or run with `INITCALL_BLACKLIST= sh scripts/boot.sh` to skip none. The full list, with what each one provides, is in [verification/initcall_trim.py](verification/initcall_trim.py).

Skipping `virtio_rng` does not delay or weaken the kernel's random generator. With and without the trim, the kernel logs `random: crng init done` about 4 ms into boot, seeded from the CPU's RDRAND and RDSEED instructions, before the virtio-rng driver would load. The driver only adds host entropy later, while the guest runs. Restoring a memory snapshot is different, because every copy resumes with the same generator state. Mjolnir handles that case with its guest agent, which mixes and credits 32 fresh host bytes through the `RNDADDENTROPY` ioctl before the VM is exposed. That path does not use virtio-rng. This guest has no Mjolnir agent yet, so snapshot copies of it would share random state. Bun's own userspace generators would also need reseeding after a restore. Skipping `svm_init` and `vmx_init` removes KVM inside the guest, which is only needed to run VMs within it. The host's KVM, managed by Mjolnir, still runs the guest.

The list came from a probe that boots with `initcall_debug` and prints the kernel's per-initcall timings. Over five probe boots the skipped initcalls cost a median of 28 ms of 63 ms of measured initcall time. In the [December 4 run](benchmarks/mjolnir-initcall-trim.json), the trimmed kernel reached the Bun hello sooner in all 18 paired boots on the pmem root. The median fell from 137 ms to 109 ms, a 21% median paired improvement against a 6% noise floor. Launch-to-exit time fell 15% and the hypervisor's peak memory fell from 117 MiB to 101 MiB. The gate was 14 of 18 wins, at least 10% improvement, and no more than 5% regression in exit time or memory. It was set from the probe estimate, before any end-to-end timing of the candidate.

Seven programs ran on both kernels with the same output, including a new one that checks random bytes, UUIDs, SHA-256 digests and clock behavior. Adding it changed the image, so the targets now pin a rebuilt archive. No candidate boot printed a kernel warning or error the reference did not. The checker rejected a log reporting repeated random bytes, and a real boot that also skipped `chr_dev_init` and so lost its console. The comparison does not cover `/dev`, `/proc` or `/sys`, which differ by design.

```sh
python3 verified-opt/run.py verification/initcall-trim.json --attribute --promote > out/initcall-trim.json
```

## Mjolnir boot agent

The image includes Mjolnir's boot agent, built from Mjolnir source by [scripts/build-agent.sh](scripts/build-agent.sh): a 1.3 MiB static binary. It is the minimal variant Mjolnir runs before its root switch. It answers readiness pings and restores a snapshot-safe state (`reseed_entropy`, `set_wall_time`), and it reads the VM generation ID. PID 1 starts it beside Bun only when the VM has a vsock device. The launcher attaches one by default.

This change was a price check, not an optimization. The gate was set before any gated timing: the hello and the exit no more than 10% later, and hypervisor memory no more than 5% higher. It was not blind, because earlier exploratory runs had suggested the vsock device costs 3–9 ms.

| Run | Hello, median paired change | Exit | Hypervisor memory | Noise floor |
| --- | --- | --- | --- | --- |
| [Recorded run](benchmarks/mjolnir-guest-agent.json) | 9.7% slower (166 → 183 ms) | 5.5% slower | 1.7% lower | 15.5% |
| [Recheck](benchmarks/recheck-3/guest-agent.json) | 4.9% slower (171 → 177 ms) | 5.7% slower | 1.0% higher | 14.0% |

The host was busy during both runs (desktop load), so absolute times are about 60% above the 109 ms headline. Both runs passed, but the first passed by only 0.3 points, and the noise floor was larger than the measured cost. Read the cost as "about 5–10%", not as a precise figure. Each run also had one candidate boot near 340 ms, about twice the median, with no matching reference outlier. Whether the agent causes that tail is not known.

The reference was the committed image with no device; the candidate was the rebuilt image with a vsock device. Six programs printed the same console lines on the reference, on the candidate, and on the new image without a device. The file listing differed only by the new `/init`, the added agent and the added `linger.js` workload, each matching the bytes the build produced. During a `linger.js` boot, the agent answered `ping` (as `"boot"`), credited a 32-byte `reseed_entropy`, and accepted `set_wall_time` while Bun ran to a clean exit. No candidate boot printed a new kernel record. The mutation stage confirmed the checks can fail:
- the console checker rejected a log with a changed exit status;
- the listing check rejected one changed library hash;
- the agent check rejected a real boot whose kernel skipped the virtio-vsock transport.

What the timing does not cover: no host talks to the agent during the benchmark boots, so the cost of Mjolnir's pings and restore requests is not included.

```sh
python3 verified-opt/run.py verification/guest-agent.json --attribute --promote > out/guest-agent.json
```

## Guest RAM without huge pages (rejected)

`GUEST_THP=off sh scripts/boot.sh` starts the hypervisor with `thp=off`, so it does not ask the host for 2 MiB pages for guest RAM. The default stays `on`, which is Cloud Hypervisor's own default. The candidate was tried on December 8, 2026 and did not pass its gate.

The idea came from a profile taken while the host had little free memory. The hypervisor then spent about 35 ms loading the kernel into guest RAM, most of the 52 ms before the guest started, and eight unrecorded exploratory rounds showed a 185 ms hello with `on` against 150 ms with `off`. The gate was written after that: 14 of 18 wins, at least 10% improvement, no more than 5% regression in exit time or memory, and a program that touches 192 MiB of fresh memory finishing no more than 5% later. Rebuilding the image for the new program freed host memory, and the kernel load dropped to about 8 ms with either setting before the recorded run began.

| Run | Hello, median paired change | Wins | Needed | 192 MiB program, launch to exit |
| --- | --- | --- | --- | --- |
| [Recorded run](benchmarks/mjolnir-guest-thp.json) | 1.0% slower (108.6 → 108.3 ms medians) | 7 of 18 | 10% | 466 → 366 ms, timer rounded to 50 ms |
| [Rerun](benchmarks/mjolnir-guest-thp-rerun.json) | 3.5% faster (137.0 → 132.3 ms) | 15 of 18 | 10.6% (noise floor) | 490 → 370 ms, 24% faster |

The recorded run is the decision. The rerun exists because the first run timed the memory program with a wait that rounds to 50 ms. It ran without the promotion step and was rejected as well.

Behavior was the same on both settings. Eight programs printed the same console lines, including the new [memtouch.js](guest/workloads/memtouch.js), and so did all 108 measured boots of each run. No candidate boot printed a new kernel record and the image file was unchanged. The checker rejected a log with one changed digit and a real boot given 96 MiB of RAM, too little for the memory program.

Two results are worth keeping, neither of which the gate asked about:

- **The memory program was faster with `off` in both runs**, by about 100 ms of 470 ms, with no overlap between the two settings in the rerun. The host had only 52–94 MiB of free memory in 2 MiB blocks at the time. Its huge-page policy is `enabled=always`, `defrag=madvise`, so with `on` the host compacts memory while the guest waits, and with `off` the guest still gets huge pages when they are free. On a host with plenty of free huge pages the difference is not measured.
- **Slow runs earlier in this README may have the same cause.** The 166–183 ms boots in the boot agent runs were put down to desktop load. A 35 ms kernel load from huge-page compaction would produce the same figures. That was not checked at the time.

Adding the memory program changed the image, so the targets now pin archive SHA-256 `ae84b30c…`. That pin also takes in the environment handoff, which had changed the image without a new pin. The boot agent target's file-listing check was updated to allow the files added since its run.

```sh
python3 verified-opt/run.py verification/guest-thp.json --attribute --benchmark > out/guest-thp.json
```

## Kernel crypto self-tests (rejected)

`CMDLINE_EXTRA=cryptomgr.notests sh scripts/boot.sh` makes the kernel skip the known-answer tests it runs on its own crypto algorithms at boot. The default keeps the tests. The candidate was tried on December 8, 2026 and did not pass its gate.

In the [recorded run](benchmarks/mjolnir-crypto-notests.json) the candidate reached the Bun hello sooner in 13 of 18 pairs, one short of the 14 required. The median paired improvement was 2.6%, against a noise floor of 13.4% on a host whose desktop was in use. The medians were 107.9 ms with the tests and 102.4 ms without. The gate (14 of 18 wins, at least 5%, no more than 5% regression in exit time or memory) was set from the probe figures below. Eight exploratory end-to-end rounds before it showed no difference that could be told from noise.

The saving is real but small. Measured inside the guest over seven probe boots each, the initcall that runs the tests fell from 5.3 ms to 0.6 ms, and the kernel started init at 50.4 ms in place of 55.5 ms. That is about 5 ms of a 108 ms boot, which this gate cannot separate from noise on this host.

Behavior was the same on both command lines. Eight programs printed the same console lines, including the SHA-256, randomness and whole-filesystem checks, and so did all 54 measured boots. No candidate boot printed a new kernel record and the image file was unchanged. The checker rejected a log with one changed digest digit, and a real boot whose command line had the new word glued to `init=`, which panics. Outside the evidence: no program in the corpus uses the kernel's own crypto API, and `/proc/crypto` is not compared.

```sh
python3 verified-opt/run.py verification/crypto-notests.json --attribute --benchmark > out/crypto-notests.json
```

## Initramfs encoding

In `initramfs` mode the launcher passes the raw cpio archive to Linux. This removes gzip decompression from every boot and increases the image loaded by the hypervisor from about 53 MiB to 110 MiB for the included build. To use the smaller image, run `ROOT_MODE=initramfs INITRAMFS=out/initramfs.cpio.gz sh scripts/boot.sh`.

On December 4, 2026, the raw image’s median launch-to-Bun time was 864 ms, compared with 1,458 ms for gzip on the same host. Raw finished sooner than gzip in all eight paired rounds. The host ran Cloud Hypervisor v53.0 on an AMD Ryzen 5 5500U with the Mjolnir PVH kernel, one guest vCPU, 512 MiB RAM, and Bun 1.4.5. Each trial started a fresh VM after one warm-up per image. Host file caches were warm and host load was uncontrolled. These timings predate the quiet console default described below and include the full kernel log. [Later runs](benchmarks/recheck) of the same comparisons use the quiet console. The [individual measurements](benchmarks/mjolnir-initramfs.txt) include LZ4 and Zstandard.

To reproduce, build the example and run:

```sh
python3 scripts/bench-boot.py out/initramfs.cpio.gz out/initramfs.cpio
```

For the four-way comparison, also encode the raw archive with `lz4 -l -9 -f out/initramfs.cpio out/initramfs.cpio.lz4` and `zstd -q -f out/initramfs.cpio -o out/initramfs.cpio.zst`, then add both paths to the benchmark command. The benchmark shuffles image order in each round. It times from immediately before launching the boot script until the host observes the example’s hello line in the serial log, polling about every millisecond. It checks for a successful guest exit and launcher termination after taking the timestamp.

Following the [Aqueduct paper’s verified-optimization approach](https://arxiv.org/abs/2610.30188), the previous image supplies the reference. The [Lean checker](verification/Archive.lean) accepts exactly when the two decoded byte arrays are equal. Its theorem shows that every pure function of those bytes gives the same result on either archive. For a fresh build, check the raw archive against its gzip counterpart with:

```sh
gzip -dc out/initramfs.cpio.gz > out/reference.cpio
lean +leanprover/lean4:v4.35.0 --run verification/Archive.lean out/reference.cpio out/initramfs.cpio
```

This verification uses Lean 4.35.0 via elan and is optional at boot. For the reported experiment we also compared the new default image against the decoded pre-change gzip artifact. Both contained 114,745,160 identical bytes (SHA-256 `a52a6c6045c969f612677a8a36037ffbf99a404790405aa83b31584a1a61f63f`). The current build adds the workload programs and a PID 1 option to choose among them, so its archive differs and the targets now pin SHA-256 `88fa3d1df13b0157ac4902f6b395a3569e9a2d5568f290890a0e397e1288b81f`. The theorem covers the decoded archive; file I/O, the host and kernel decoders, available guest memory, and wall-clock latency are outside its scope. The timings establish a result for this host and workload. A global minimum would require a defined set of allowable boot designs and a lower bound for that set.

## Quiet kernel console

The default command line includes `quiet` in both root modes. Without it the kernel writes about 19 kB of boot messages through the emulated serial port before Bun starts, and that output took about 40% of the launch-to-Bun time. With `quiet` the serial log holds your program's output, PID 1's status lines, and kernel warnings, errors, and panics. To see the full kernel log while debugging a boot, run:

```sh
ROOT_MODE=initramfs CMDLINE="console=ttyS0 reboot=k panic=1 rdinit=/init" sh scripts/boot.sh
```

In the [December 4 run](benchmarks/mjolnir-quiet-console.json) on the same host, the quiet command line finished sooner in all 16 paired boots of the same image. The median launch-to-Bun time fell from 931 ms to 544 ms, a median paired improvement of 41%. The acceptance rule was 12 of 16 wins and at least 20%. It was set after a six-round exploratory run that suggested about 40% and before the recorded run. A [later run](benchmarks/recheck/quiet-console.json) under the current gate, on a faster host state, gave 18 of 18 wins and a 65% improvement.

The [console checker](verification/Console.lean) compares the serial logs of one verbose and one quiet boot. It drops lines that begin with a kernel timestamp such as `[    0.706381] ` and accepts when the remaining lines are equal. Lean proves that an accepted pair agrees on anything computed from those lines, and that removing kernel records alone cannot change them. The comparison covers the bundled example on one boot per command line. A program line that itself begins with a kernel-style timestamp would be ignored, and a kernel message printed in the middle of a program line would be reported as a difference. Reproduce with:

```sh
python3 verified-opt/run.py verification/quiet-console.json --benchmark > out/quiet-console.json
```

## Reuse the verification workflow

The [portable harness and adoption guide](verified-opt/README.md) includes a runnable Python-to-Lean example and a manifest for this repository’s boot comparison. After building the guest, run the full verification and timing workflow with:

```sh
python3 verified-opt/run.py verification/boot.json --benchmark > out/verified-boot.json
```

After a promotion changes the launcher default, re-run the earlier targets. Their verdicts were measured against the old default. The [December 4 results](benchmarks/recheck) kept every earlier decision: raw beat gzip, the quiet console passed its gate, and fast Zstandard lost all 18 pairs.

```sh
for t in boot fast-zstd quiet-console; do python3 verified-opt/run.py verification/$t.json --benchmark > out/recheck-$t.json; done
```
