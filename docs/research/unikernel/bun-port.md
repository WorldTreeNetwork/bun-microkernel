# What it takes to run Bun on a unikernel

Written December 9, 2026. Measurements are of Bun 1.4.5, the binary this repo ships. Statements about Bun's internals or about unikernel projects are **unverified** unless a measurement is given. The effort figures at the end are estimates, not measurements.

## Summary

There are two ways to do this, and only one is realistic.

| Route | What it means | Effort | Verdict |
| --- | --- | --- | --- |
| Run the existing Linux binary | A unikernel that loads Linux programs and answers their system calls | Days to a first hello if the kernel is close; weeks to a guest equal to today's | Worth one spike |
| Compile Bun for a unikernel target | Port JavaScriptCore, Bun's I/O layer and its C libraries to a new OS | A team for a year or more, plus a fork to maintain | Not realistic |

For the first route, the measured requirements are modest in count and awkward in kind:

- **51 distinct system calls** across the hello and the nine workload programs.
- **About 10 GiB of address space reserved** for a hello in a 512 MiB guest, so memory must be mapped lazily.
- **One mapping that is writable and executable at once**, for the JIT.
- **Thirteen signal handlers** installed before the first line of JavaScript.
- **Pseudo-files under `/proc` and `/sys`** read at start.

Kernel compatibility is also only part of the work. The guest today has a second process, a persistent-memory root and a vsock channel, and each needs an answer on a unikernel.

## How this was measured

- **Tool:** [tools/syscount.c](tools/syscount.c), a small tracer that counts system calls by number across all threads and logs opened paths and memory requests.
- **Runs:** `bun guest/main.js` and each program in [guest/workloads](../../../guest/workloads), once each.
- **Where:** on the host (Linux 7.2, glibc), not in the guest. The guest has no cgroup files and one CPU, so start-up reads differ slightly there.

The corpus is narrow. It has no HTTP server, no outbound TLS, no child process, no file watcher, no worker threads from JavaScript, no native add-on and no package install. A real application will reach system calls this trace never saw.

## The binary

| Property | Value | Why it matters |
| --- | --- | --- |
| Size | 107 MB | Must be mapped from an image on demand, not copied into memory at boot |
| Type | Fixed-address executable loaded at `0x200000`, not position-independent | Some unikernels load only position-independent programs (unverified) |
| Linking | Dynamic, against glibc: `libc`, `libpthread`, `libdl`, `libm` and `ld-linux-x86-64.so.2` | The kernel must run glibc's loader, or supply its own C library that matches glibc's interface |
| Thread-local storage | 22 KB segment | Needs `arch_prctl` and the usual thread set-up |
| Imports from the C library | 394 symbols | The outer bound of what Bun can ask for |

Bun also publishes a musl build (unverified). It may suit some unikernels better and is worth tracing the same way.

## What the kernel must provide

Counts are totals over the ten runs.

### Memory

| Need | Evidence |
| --- | --- |
| Lazy, overcommitted anonymous mappings | Three `MAP_NORESERVE` reservations in every run: 8 GiB, 1 GiB and 1 GiB. A kernel that backs mappings with real memory at once cannot start Bun in a small guest. |
| A mapping that is readable, writable and executable together | One per run, about 1 GiB reserved, for the JIT. A kernel that forbids this by policy stops JavaScriptCore's compilers. |
| `mprotect`, `madvise`, `munmap`, `brk` | 110, 291, 31 and 30 calls. The `madvise` requests seen were no-huge-pages, will-need, and the two fork hints. |
| File mappings of the binary and libraries | Private mappings of `bun` and four libraries by the loader. |

### Threads and signals

| Need | Evidence |
| --- | --- |
| Threads through `clone3` | 0 threads for the hello, up to 9 for a program that lists files or allocates heavily. glibc falls back to `clone` if `clone3` is missing. |
| `futex` | 1,135 calls, the most frequent call overall. |
| `rseq`, `set_robust_list`, `set_tid_address`, `gettid`, `sched_getaffinity` | Called for every thread. glibc tolerates `rseq` being absent. |
| Signal handlers on an alternate stack | 13 or 14 `rt_sigaction` calls per run, plus `sigaltstack` and `rt_sigprocmask`. JavaScriptCore is reported to use signals to pause threads for garbage collection and to catch faults (unverified). A kernel with partial signal support is the likeliest place for a failure that is hard to diagnose. |

### Files

| Need | Evidence |
| --- | --- |
| Ordinary file calls | `openat`, `open`, `read`, `write`, `close`, `lseek`, `fstat`, `newfstatat`, `statx`, `access`, `readlink`, `getdents64`, `getcwd`, `fcntl`, `mkdir`, `close_range`. |
| `/proc/self/maps`, `/proc/self/statm`, `/proc/self/cgroup`, `/proc/self/fd/N` | Read at start or during the file programs. |
| `/proc/sys/vm/overcommit_memory`, `/proc/sys/vm/mmap_min_addr` | Read by the allocator. |
| `/sys/kernel/mm/transparent_hugepage/enabled`, `/sys/devices/system/cpu/online`, `/sys/devices/system/node/` | Read at start. |
| cgroup `memory.max`, `memory.high`, `cpu.max` | Read at every level of the cgroup tree to size the heap and thread pools. Absent in the guest today, so Bun copes without them. |
| Terminal `ioctl` | `TCGETS2` on the standard streams, three per run. |

Most of these reads probably fail soft when the file is missing, since the current guest already lacks the cgroup files. Each one still needs checking, because a wrong answer (for example a tiny memory limit) is worse than no answer.

### Events, network, clock and entropy

| Need | Evidence |
| --- | --- |
| `epoll_create1`, `epoll_ctl`, `epoll_pwait2`, `eventfd2` | The event loop. `epoll_pwait2` is a newer call (Linux 5.11). Whether Bun falls back to `epoll_pwait` was not tested. |
| Sockets | `socket`, `bind`, `connect`, `getsockname`, `sendto`, `recvmsg`, seen only in the DNS program. |
| `getrandom` | 82 calls. |
| Clock | No clock system call appears: time is read through the vDSO. A unikernel must supply a vDSO or the equivalent, or every time read becomes a real call or a failure. |
| `uname`, `sysinfo`, `prlimit64`, `prctl`, `getpid`, `kill`, `exit_group` | Small, but each must return something sensible. `prctl` was used only to name memory regions. |

**No `io_uring` call appeared in any run.** Bun is reported to use it for some file operations on Linux (unverified). If it does, it was not on a path these programs take.

### Imported but not exercised

The binary imports these, so some application will eventually call them:

- **Processes:** `fork`, `vfork`, `execve`, `wait4`, `waitpid`, `setsid`, `setpgid`. `Bun.spawn` and `child_process` cannot work on a single-process kernel.
- **File watching:** `inotify_init1`, `inotify_add_watch`.
- **Fast paths:** `sendfile`, `splice`, `sendmmsg`, `recvmmsg`, `fallocate`, `posix_fadvise`.
- **Other descriptors:** `signalfd`, `socketpair`, `pipe2`, `poll`, `ppoll`, `select`.
- **Loading code:** `dlopen`, `dlsym`, for native add-ons and the foreign function interface.
- **Users and names:** `getpwnam_r`, `getaddrinfo`, `getifaddrs`.
- **Raw system calls:** the generic `syscall` function, which can reach anything, including `io_uring`.

## What the guest must provide around the kernel

Kernel compatibility gets Bun running. Matching what this repo does today takes more.

| Today on Linux | On a unikernel |
| --- | --- |
| Boots as a PVH kernel on Cloud Hypervisor | The unikernel must boot the same way, or Mjolnir needs a second boot path. Check this before anything else. |
| Root is ext4 on virtio-pmem with DAX, so the 107 MB binary is mapped from the host's page cache | Needs a pmem or virtio-fs driver with direct mapping. Without one the image is read through a block device or copied into memory. Copying cost about 59 ms here (the 195 → 136 ms pmem change). |
| PID 1 writes `resolv.conf`, reads the environment frame over vsock, prints the exit line and powers off | These duties move into the unikernel's start-up code or a wrapper linked with it. Needs a vsock driver. |
| Mjolnir's boot agent runs as a second process | No second process exists. Its duties (readiness ping, entropy reseed after snapshot restore, wall-clock set, generation ID) must be built into the unikernel or dropped. |
| Serial console, quiet kernel log | The unikernel's own log lines must be silenced or filtered, as the console checker filters kernel records today. |
| Kernel entropy ready about 4 ms into boot | The unikernel's `getrandom` must be seeded from the CPU or the host before Bun's first call. |

The verification harness carries over as it is: the same workload corpus, the same console checker, the same paired gate.

## Work breakdown

Estimates for the binary-compatible route, assuming one person who knows this repo. They are judgement, not measurement.

| Stage | Work | Estimate | Ends when |
| --- | --- | --- | --- |
| 0. Paper check | Compare the 51 calls, the memory needs and the boot path against each candidate's current documentation | 1–2 days | A candidate survives, or none does |
| 1. First hello | Build an image with Bun and its libraries; boot it on Cloud Hypervisor | 2–5 days if the candidate is close; open-ended if a call is missing | `hello` prints |
| 2. Corpus | All workload programs print the same lines as on Linux | 1–3 weeks, mostly finding and fixing missing calls and pseudo-files | The console checker passes |
| 3. Guest parity | Environment over vsock, exit line, DNS, boot agent duties, mapped root image | 2–4 weeks, likely with patches to the unikernel | The existing targets pass |
| 4. Real applications | HTTP server, outbound TLS, whatever the first real program uses | Unknown | It runs under load |
| Ongoing | Re-run the corpus on every Bun release and every unikernel release | Hours per release, more when something breaks | Never |

Stage 0 costs almost nothing and can end the whole direction. Stages 2 and 3 are where a spike turns into a project.

## What would stop it

- **No PVH or Cloud Hypervisor boot** on the candidate.
- **Eager memory mapping**, which makes the 8 GiB reservation fail.
- **A ban on writable-and-executable memory.** Bun can run with the JIT off (unverified), but far slower, which defeats the purpose.
- **Incomplete signals or thread suspension**, showing up as rare hangs during garbage collection.
- **No direct-mapped root image**, which gives back the 59 ms the pmem root saved.
- **The application needs child processes.**

## What it would buy

From [baseline.md](baseline.md): the kernel owns about 66 ms of the 109 ms boot, and a minimal Linux config is expected to remove part of that with no compatibility risk. A unikernel's gain is whatever remains after that config, minus anything lost on the root image. That figure does not exist until the minimal config has been measured, which is why [spikes.md](spikes.md) orders the work that way.

## A cheap test before any unikernel

Run Bun on Linux under a seccomp filter that allows only the 51 measured calls and fails the rest with `ENOSYS`. Then run a real application the same way. Every extra call it needs is a line item for stage 2, found in an afternoon and without leaving Linux.
