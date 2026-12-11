# Directions

Ordered from least to most effort. Statements about outside projects are **unverified** unless a source is given: they are recalled, not checked against current documentation.

## Summary

| Direction | Fits Bun | Fits indexer | Effort | Status |
| --- | --- | --- | --- | --- |
| A. Minimal Linux config | Yes | Yes | Days | Recommended first |
| B. Linux-compatible unikernel | Maybe | Unlikely | Days to spike, unknown to finish | Spike after A |
| C. Native Rust unikernel | No | Unlikely | Weeks or more | Not planned |
| D. Bare metal in Zig or Rust | No | No | Months | Not planned |
| E. Real microkernel | No | No | Months | Not planned |

## A. Minimal Linux config

Build Linux with only what the guest uses: PVH entry, virtio (pmem, net, block, vsock, console), ext4 with DAX, TCP/IP, and nothing else.

- **Why first:** full compatibility for both workloads, and it sets the number every other direction must beat.
- **What it should gain:** a much smaller kernel file, less time loading it, and fewer initcalls. The current kernel spends 66 ms from entry to PID 1 (measured), 28 ms of initcalls are already skipped by flags (measured), and the rest is the ceiling.
- **Starting points (unverified):** `make tinyconfig` plus additions, or the guest configs Firecracker publishes for its microVMs.
- **Costs:** someone owns a kernel config and rebuilds for security updates. Features Mjolnir relies on must be kept: check what the stock config enables for snapshots, memory ballooning and the generation ID.
- **To check:**
  - Which options the Mjolnir kernel enables that this guest never uses. The `initcall_debug` probe already lists them by cost.
  - Whether one config can serve both workloads, or the indexer needs a second with SMP and more filesystems.
  - Whether Mjolnir can select a kernel per guest.

## B. Linux-compatible unikernel

A single-address-space kernel that loads an unmodified Linux binary and implements enough system calls for it. Candidates (all unverified):

| Project | Recalled properties | Check first |
| --- | --- | --- |
| Nanos | Runs static and dynamic Linux binaries, one process with threads, own filesystem, built with the `ops` tool | Cloud Hypervisor and PVH boot, io_uring, JIT memory permissions, vsock |
| OSv | Runs Linux binaries with its own libc layer, boots in milliseconds on Firecracker, read-only and ZFS filesystems | glibc compatibility with current Bun, static binaries, vsock |
| Unikraft | Library OS with a binary-compatibility loader, very small images | Cloud Hypervisor support, how much of Bun's system call set is covered |

- **Why it might work for Bun:** the same binary runs, so a spike is cheap.
- **Risks:**
  - Bun's system call surface is wide. One missing call fails at run time, possibly only on some code path.
  - Every Bun upgrade is a new compatibility test.
  - One process only, so the boot agent has no place to run (see [workloads.md](workloads.md)).
  - No pmem with DAX is likely, so the root image may have to be read through a block device or loaded into memory, which cost 59 ms when this repo did it (measured, 195 → 136 ms for the pmem change).
- **Why not for the indexer:** it depends on large file mappings, file locks and a mature network stack, which are where these kernels are weakest (unverified).

## C. Native Rust unikernel

Compile the program against a unikernel target in place of Linux. Hermit is the known candidate: its own Rust target, a Rust network stack, runs on QEMU and Firecracker (unverified).

- **Fits:** a small Rust service with plain sockets and little file I/O.
- **Does not fit Bun:** Bun is not a Rust program and has no such target.
- **Does not fit the indexer without rework:** memory-mapped segments, the async runtime's polling, file locks and WebRTC and QUIC dependencies would each need porting or replacing (unverified).

## D. Bare metal in Zig or Rust

Write the kernel pieces directly: boot, memory, virtio drivers, a network stack.

- No established Zig unikernel to build on (unverified). Rust has reusable crates for virtio and TCP/IP, but they are parts, not a system.
- Only sensible for a purpose-built program designed around it from the start.

## E. Real microkernel

seL4, Redox and similar. The kernel is small because drivers, filesystems and the network stack live outside it, and those would still have to be supplied or ported. This moves the work without removing it, for both workloads.

## Not a kernel question

Some of what makes a guest "known and portable" does not depend on the kernel:

- A read-only root image with a pinned hash, already in place.
- Environment delivered over vsock, already in place.
- A manifest stating vCPUs, memory, devices and volumes.
- A separate data volume for state, not yet in place.
