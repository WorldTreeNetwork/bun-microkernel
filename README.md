# bun-microkernel

Run a Bun program in a one-vCPU Linux guest on a Mjolnir host. The launcher starts Cloud Hypervisor directly with Mjolnir’s PVH kernel. Mjolnir’s `mj spawn` workflow expects a virtiofs root and a guest agent. This guest boots from an initramfs and runs Bun as its only workload, so use `scripts/boot.sh` to launch it.

## Run the included example

On the x86-64 Mjolnir host, you need access to `/dev/kvm`, the kernel at `/var/lib/mjolnir/vmlinux-ch`, and Cloud Hypervisor at `/usr/local/bin/cloud-hypervisor`. Building the image requires `bun`, `musl-gcc`, `python3`, and `gzip`. The build expects the host’s glibc libraries under `/usr/lib` and its loader at `/usr/lib64/ld-linux-x86-64.so.2`.

From the repository root, build the image, boot it, and read the guest output:

```sh
sh scripts/build.sh
sh scripts/boot.sh
tail -n 20 out/serial.log
```

Look for `bun-microkernel: hello sum=10` followed by the Bun version, then `bun-microkernel: exit 0`. For an automated smoke test of the included example, run `sh scripts/check.sh` after building. It boots the image, checks the default serial log for the hello and success markers, and prints `ok`.

## Run your own program

1. Put your program in [guest/main.js](guest/main.js). The build copies this one application file into the guest as `/app/main.js`. If your program imports other JavaScript files or packages, bundle them into the entry file first. Include any files it reads at runtime in the image by updating [scripts/build.sh](scripts/build.sh).
2. Run `sh scripts/build.sh` after each change. It recreates `out/rootfs` and packs Bun, its runtime libraries, the program, and a static `/init` into `out/initramfs.cpio.gz`.
3. Run `sh scripts/boot.sh`. You can boot the same image repeatedly. Each boot starts with a fresh guest filesystem and replaces the serial log.

Inside the guest, [PID 1](guest/init.c) mounts the runtime filesystems and starts `/bin/bun /app/main.js`. Standard output and standard error go to the serial log. When Bun finishes, PID 1 records `bun-microkernel: exit <code>` or `bun-microkernel: signal <number>` and powers off the VM. Use that line to determine your program’s result. The launcher’s shell exit status belongs to Cloud Hypervisor.

## Configuration

Set overrides on the command that uses them. For example, `MEMORY=1G sh scripts/boot.sh` runs the existing image with 1 GiB of guest RAM.

| Command | Variable | Default | Purpose |
| --- | --- | --- | --- |
| Build | `BUN` | `bun` on the host PATH | Bun executable to package |
| Boot | `KERNEL` | `/var/lib/mjolnir/vmlinux-ch` | PVH kernel |
| Boot | `CLOUD_HYPERVISOR` | `/usr/local/bin/cloud-hypervisor` | Hypervisor executable |
| Boot | `MEMORY` | `512M` | Guest RAM |
| Boot | `INITRAMFS` | `out/initramfs.cpio.gz` | Guest image to boot |
| Boot | `SERIAL` | `out/serial.log` | Guest console output file |
| Check | `TIMEOUT` | `20` | Maximum seconds for the example boot |
