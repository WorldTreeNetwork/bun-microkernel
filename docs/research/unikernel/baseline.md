# Baseline: the current guest

Everything here is measured in this repo. Host: AMD Ryzen 5 5500U, Cloud Hypervisor v53.0, one vCPU, 512 MiB guest RAM, Bun 1.4.5. See the [README](../../../README.md#current-numbers) for the full account.

## Numbers to beat

| Measure | Value | Source |
| --- | --- | --- |
| Launch to Bun's first output | 109 ms (96–120 over 18 boots) | [report](../../../benchmarks/mjolnir-initcall-trim.json) |
| Launch to hypervisor exit | 141 ms | same |
| Hypervisor peak memory | 101 MiB | same |
| Root image on disk | 110 MiB | same |
| Kernel file | 36 MB stripped ELF, about 29 MB loaded | `/var/lib/mjolnir/vmlinux-ch`, Linux 6.12.8 |

Those figures predate the boot agent, which adds roughly 5–10%.

## Where the 109 ms goes

| Phase | Time | Who owns it |
| --- | --- | --- |
| Launch to kernel entry | 32 ms | Hypervisor: process start, loading the kernel into guest RAM |
| Kernel entry to PID 1 | 66 ms | Kernel: this is the part a smaller kernel can cut |
| PID 1 to Bun hello | 9 ms | Bun and PID 1 |

After the hello, the hypervisor takes about 26 ms to tear down. That did not respond to any guest setting tried.

## What a different kernel can and cannot change

- **Can change: the 66 ms in the kernel.** Initcalls measured 63 ms before the trim, and 28 ms of that is already skipped by command-line flags. A kernel built without the unused code removes more and needs no skip list.
- **Can change: part of the 32 ms before kernel entry.** Loading a 29 MB kernel took about 8 ms on a host with free huge pages and 35 ms when the host had to compact memory. A smaller kernel shrinks both.
- **Can change: guest memory setup.** Memory map initialisation cost about 4 ms per 256 MiB of guest RAM.
- **Cannot change: hypervisor start and teardown.** Those are inside Cloud Hypervisor.
- **Cannot change: Bun's own 9 ms.**

So the ceiling for a kernel change is roughly 70–80 ms of the 109 ms, and a unikernel that boots in single-digit milliseconds would still leave a boot of about 40–50 ms on this hypervisor.

## Noise

On this host the paired noise floor ranged from 5% to 20% depending on desktop load. The last two candidates, worth about 5 ms each, were real but could not pass the gate. A kernel change should be worth tens of milliseconds, well above that floor. Image and kernel size are not noisy at all and can be gated exactly.
