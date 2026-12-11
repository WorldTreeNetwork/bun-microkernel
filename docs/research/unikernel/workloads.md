# Reference workloads

Two workloads mark the ends of the range. A full standard Linux image, as used for build machines, is a third category and is out of scope here.

## Bun: short-lived, start-time sensitive

Runs one JavaScript program and exits. Many copies, started on demand, on any Mjolnir server.

What it needs from a kernel:

| Need | Notes |
| --- | --- |
| Linux system call interface | Bun ships as a Linux binary linked against glibc. There is no other target to compile for. |
| Executable memory for the JIT | JavaScriptCore maps memory writable, then executable. |
| Threads | None for the hello, up to nine in the traced workloads, even on one vCPU. |
| Event polling | epoll. No io_uring call appeared in the traced programs; see [bun-port.md](bun-port.md). |
| Read-only root with files mapped on demand | Today: ext4 on virtio-pmem with DAX. |
| Serial console, vsock | Output, environment delivery and the boot agent. |
| Network, optional | Off unless the launcher is given an address and a TAP device. |
| Entropy and clock | Ready about 4 ms into boot today (measured). |

What it does not need: a writable disk, more than one process besides the boot agent, more than one vCPU, device hot-plug, nested virtualisation.

**The second process matters.** PID 1 starts Mjolnir's boot agent beside Bun. Most unikernels run exactly one process, so the agent's duties (readiness ping, entropy reseed, wall-clock set) would have to move into the unikernel or into the program.

## Indexer: long-lived, state-heavy

`index-server` and its crawler: a Rust workspace serving an 8–20 GB index of about 100 million records. Runs for days in a VM with 4 cores and 8 GiB RAM.

What it needs from a kernel:

| Need | Notes |
| --- | --- |
| Demand-paged file mappings with a page cache | Chunks are served from memory maps over multi-gigabyte segment files. |
| Persistent filesystem with atomic rename and advisory locks | The publisher swaps manifests by rename and holds `.publish.lock`. |
| Full TCP/IP, v4 and v6, TCP and UDP | HTTP, Torznab, a tracker, QUIC and WebRTC, plus outbound HTTPS and DNS. |
| Several cores | The index build uses four for about an hour. |
| Signals | SIGHUP reloads the manifest. |
| Async readiness polling | For the async runtime. |

Start time does not matter for a server that runs for days. What would help is a small prebuilt root image, identical on every server, with the index on a separate volume synced over btrfs or from an S3-compatible store.

## What follows

- The indexer uses the parts of Linux that are hardest to replace. A minimal Linux config is the only direction that fits it.
- Bun's needs are narrow at the device level but wide at the system call level. It is a candidate for a Linux-compatible unikernel and nothing more exotic.
- A static Rust or Zig binary with modest needs (no large mappings, one process) is the workload a native unikernel suits best. Neither reference workload is that.
