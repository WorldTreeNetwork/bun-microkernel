# bun-microkernel

Run a Bun program in a one-vCPU Linux guest on a Mjolnir host. The launcher starts Cloud Hypervisor directly with Mjolnir’s PVH kernel. Mjolnir’s `mj spawn` workflow expects a virtiofs root and a guest agent. This guest boots from its own small root image and runs Bun as its only workload, so use `scripts/boot.sh` to launch it.

## Current numbers

**109 ms from launching the hypervisor to Bun's first line of output**, measured on December 4, 2026 with the default launcher. The figures are medians from the [recorded run](benchmarks/mjolnir-initcall-trim.json) on an AMD Ryzen 5 5500U with Cloud Hypervisor v53.0, the Mjolnir PVH kernel, one vCPU, 512 MiB of guest RAM, and Bun 1.4.5.

| Measure | Value |
| --- | --- |
| Launch to Bun hello | 109 ms (range 96–120 over 18 boots) |
| Launch to hypervisor exit | 141 ms |
| Hypervisor peak memory | 101 MiB |
| Root image on disk | 110 MiB (512 MiB sparse file) |

A 5-boot profile of the new default, taken right after that run, splits the time before the hello like this:

| Phase | Time |
| --- | --- |
| Launch to kernel entry | 32 ms |
| Kernel entry to PID 1 | 66 ms |
| PID 1 to Bun hello | 9 ms |

Each change to the launcher default passed a paired gate against the default before it:

| Change | Launch to Bun hello | Paired result | Evidence |
| --- | --- | --- | --- |
| Raw cpio in place of gzip | 1,458 → 864 ms | 8 of 8 wins | [samples](benchmarks/mjolnir-initramfs.txt) |
| [Quiet kernel console](#quiet-kernel-console) | 931 → 544 ms | 16 of 16 wins, 41% | [report](benchmarks/mjolnir-quiet-console.json) |
| [Root on persistent memory](#root-on-persistent-memory) | 195 → 136 ms | 18 of 18 wins, 30% | [report](benchmarks/mjolnir-pmem-root.json) |
| [Skip unused kernel initcalls](#skipped-kernel-initcalls) | 137 → 109 ms | 18 of 18 wins, 21% | [report](benchmarks/mjolnir-initcall-trim.json) |

Each row compares two configurations within one run. The host was much faster during the last two runs than during the first two, so the rows do not chain into one total. After each promotion, the earlier comparisons were re-run against the new default and every decision held ([after pmem root](benchmarks/recheck), [after initcall trim](benchmarks/recheck-2)).

To measure the current default on your host after building:

```sh
python3 scripts/bench-boot.py --profile --variant pmem ROOT_MODE=pmem
```

## Run the included example

On the x86-64 Mjolnir host, you need access to `/dev/kvm`, the kernel at `/var/lib/mjolnir/vmlinux-ch`, and Cloud Hypervisor at `/usr/local/bin/cloud-hypervisor`. Building the image requires `bun`, `musl-gcc`, `python3`, `gzip`, e2fsprogs (`mke2fs`, `debugfs`), and `unshare` with unprivileged user namespaces. The build expects the host’s glibc libraries under `/usr/lib` and its loader at `/usr/lib64/ld-linux-x86-64.so.2`.

From the repository root, build the image, boot it, and read the guest output:

```sh
sh scripts/build.sh
sh scripts/boot.sh
tail -n 20 out/serial.log
```

Look for `bun-microkernel: hello sum=10` followed by the Bun version, then `bun-microkernel: exit 0`. For an automated smoke test of the included example, run `sh scripts/check.sh` after building. It boots the image, checks the default serial log for the hello and success markers, and prints `ok`.

## Run your own program

1. Put your program in [guest/main.js](guest/main.js). The build copies this one application file into the guest as `/app/main.js`. If your program imports other JavaScript files or packages, bundle them into the entry file first. Include any files it reads at runtime in the image by updating [scripts/build.sh](scripts/build.sh).
2. Run `sh scripts/build.sh` after each change. It recreates `out/rootfs` with Bun, its runtime libraries, the program, and a static `/init`, then packs that tree as the ext4 root image `out/rootfs.ext4` and as `out/initramfs.cpio` with a gzip copy.
3. Run `sh scripts/boot.sh`. You can boot the same image repeatedly. Each boot starts with a fresh guest filesystem and replaces the serial log. The guest can write anywhere on its root; those writes stay in host memory and never reach the image file.

Inside the guest, [PID 1](guest/init.c) mounts the runtime filesystems and starts `/bin/bun /app/main.js`. Standard output and standard error go to the serial log. When Bun finishes, PID 1 records `bun-microkernel: exit <code>` or `bun-microkernel: signal <number>` and powers off the VM. Use that line to determine your program’s result. The launcher’s shell exit status belongs to Cloud Hypervisor.

## Configuration

Set overrides on the command that uses them. For example, `MEMORY=1G sh scripts/boot.sh` runs the existing image with 1 GiB of guest RAM.

| Command | Variable | Default | Purpose |
| --- | --- | --- | --- |
| Build | `BUN` | `bun` on the host PATH | Bun executable to package |
| Boot | `KERNEL` | `/var/lib/mjolnir/vmlinux-ch` | PVH kernel |
| Boot | `CLOUD_HYPERVISOR` | `/usr/local/bin/cloud-hypervisor` | Hypervisor executable |
| Boot | `MEMORY` | `512M` | Guest RAM |
| Build | `ROOTFS_SIZE` | `512M` | Size of the ext4 root filesystem (the file is sparse) |
| Boot | `INITCALL_BLACKLIST` | from [scripts/defaults.sh](scripts/defaults.sh) | Kernel initcalls to skip, comma-separated; set it empty to skip none |
| Boot | `ROOT_MODE` | `pmem`, from [scripts/defaults.sh](scripts/defaults.sh) | `pmem` maps the ext4 image as the root; `initramfs` unpacks the cpio archive |
| Boot | `ROOTFS` | `out/rootfs.ext4` | Root image for `pmem` |
| Boot | `INITRAMFS` | `out/initramfs.cpio` | Archive for `initramfs` (falls back to gzip for older builds) |
| Boot | `APP` | `/app/main.js` | Program in the image to run, e.g. `/app/workloads/timer.js` |
| Boot | `SERIAL` | `out/serial.log` | Guest console output file |
| Boot | `CMDLINE` | depends on `ROOT_MODE`; see [scripts/boot.sh](scripts/boot.sh) | Kernel command line |
| Check | `TIMEOUT` | `20` | Maximum seconds for the example boot |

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

The launcher passes `initcall_blacklist=` to skip nine kernel initcalls for devices and features this guest never uses. Without them the guest has no `/dev/loop*`, `/dev/ram*`, `/dev/hwrng` or `/dev/kvm`, no NVMe support, no jitter-entropy generator in the kernel crypto API, no ACPI PM timer as a backup clocksource, and no `/sys/module/*/parameters` for built-in drivers. Randomness still comes from the kernel's CPU-seeded generator, and the clock is still the paravirtual KVM clock. If your program needs one of the skipped features, remove it from `INITCALL_BLACKLIST_DEFAULT` in [scripts/defaults.sh](scripts/defaults.sh), or run with `INITCALL_BLACKLIST= sh scripts/boot.sh` to skip none. The full list, with what each one provides, is in [verification/initcall_trim.py](verification/initcall_trim.py).

Skipping `virtio_rng` does not delay or weaken the kernel's random generator. With and without the trim, the kernel logs `random: crng init done` about 4 ms into boot, seeded from the CPU's RDRAND and RDSEED instructions, before the virtio-rng driver would load. The driver only adds host entropy later, while the guest runs. Restoring a memory snapshot is different, because every copy resumes with the same generator state. Mjolnir handles that case with its guest agent, which mixes and credits 32 fresh host bytes through the `RNDADDENTROPY` ioctl before the VM is exposed. That path does not use virtio-rng. This guest has no Mjolnir agent yet, so snapshot copies of it would share random state. Bun's own userspace generators would also need reseeding after a restore. Skipping `svm_init` and `vmx_init` removes KVM inside the guest, which is only needed to run VMs within it. The host's KVM, managed by Mjolnir, still runs the guest.

The list came from a probe that boots with `initcall_debug` and prints the kernel's per-initcall timings. Over five probe boots the skipped initcalls cost a median of 28 ms of 63 ms of measured initcall time. In the [December 4 run](benchmarks/mjolnir-initcall-trim.json), the trimmed kernel reached the Bun hello sooner in all 18 paired boots on the pmem root. The median fell from 137 ms to 109 ms, a 21% median paired improvement against a 6% noise floor. Launch-to-exit time fell 15% and the hypervisor's peak memory fell from 117 MiB to 101 MiB. The gate was 14 of 18 wins, at least 10% improvement, and no more than 5% regression in exit time or memory. It was set from the probe estimate, before any end-to-end timing of the candidate.

Seven programs ran on both kernels with the same output, including a new one that checks random bytes, UUIDs, SHA-256 digests and clock behavior. Adding it changed the image, so the targets now pin a rebuilt archive. No candidate boot printed a kernel warning or error the reference did not. The checker rejected a log reporting repeated random bytes, and a real boot that also skipped `chr_dev_init` and so lost its console. The comparison does not cover `/dev`, `/proc` or `/sys`, which differ by design.

```sh
python3 verified-opt/run.py verification/initcall-trim.json --attribute --promote > out/initcall-trim.json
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
