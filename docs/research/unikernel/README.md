# Unikernel directions

Research notes on running Mjolnir workloads with less than a full Linux kernel. Started December 9, 2026. Nothing here is decided, and nothing here has been built.

## The question

This repo boots Bun in 109 ms on Mjolnir's stock 36 MB Linux kernel with almost no userspace. Despite the name it is not a microkernel or a unikernel. Can a smaller kernel, or no general-purpose kernel at all, give a guest that is smaller, starts faster and has less attack surface, for an effort that is worth it?

## Files

| File | Holds |
| --- | --- |
| [baseline.md](baseline.md) | What the current guest measures. Any direction has to beat these numbers. |
| [workloads.md](workloads.md) | What the two reference workloads, Bun and the indexer, need from a kernel. |
| [directions.md](directions.md) | The candidate directions, what is known about each, and what to check. |
| [bun-port.md](bun-port.md) | What Bun needs from a kernel, measured by tracing it, and the work to run it on a unikernel. |
| [spikes.md](spikes.md) | Proposed experiments, in order, with a pass condition for each. |
| [tools/syscount.c](tools/syscount.c) | The system call tracer used for `bun-port.md`. |

## Position so far

1. **Minimal Linux config first.** It serves both workloads, keeps full compatibility and gives the number every other direction is compared against.
2. **Linux-compatible unikernels second**, and only for Bun. They run the same binary, so a spike costs days, not months.
3. **Native unikernels and real microkernels are not planned.** The indexer needs a page cache, a real filesystem and a full network stack. Bun would need JavaScriptCore ported.

**Update, December 10, 2026:** the Bun spike was run on Nanos ahead of this order. See the result in [spikes.md](spikes.md) and [unikernel/nanos](../../../unikernel/nanos/README.md). It was faster than expected and needed kernel patches, as expected.

## How to read these notes

Each claim is marked by where it comes from:

- **Measured**: taken in this repo, with a link to the report or README section.
- **Unverified**: recalled, not checked against the project's current documentation. Check before relying on it, and replace the mark with a source when you do.

## Where the work would live

Open. The current leaning:

- Launcher, PID 1, image build and the verification loop stay in this repo and are generalised beyond Bun.
- A minimal kernel config probably belongs with Mjolnir, which ships the kernel today.
- A unikernel spike goes in a separate throwaway repo, so a different toolchain does not shape this one.
