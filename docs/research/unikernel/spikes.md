# Proposed spikes

None has been run. Each has a pass condition set in advance, in the spirit of the [verified improvement loop](../../../.claude/skills/verified-improvement/SKILL.md). Record results here with a link to the evidence.

## 1. Minimal Linux config for the Bun guest

- **Do:** build Linux 6.12 from a minimal config with only what [baseline.md](baseline.md) lists as used. Boot the existing image with `KERNEL=<new> sh scripts/boot.sh`.
- **Behaviour check:** the existing workload corpus prints the same console lines on both kernels, checked by [Console.lean](../../../verification/Console.lean).
- **Pass:** kernel file under half of 36 MB, and launch-to-hello at least 15% faster in 14 of 18 pairs, with the gate written before the recorded run.
- **Also record:** the initcall list, so the launcher's skip list can be dropped.
- **Stop if:** the gain is under the noise floor. Then the stock kernel with flags is already close enough.

## 2. Indexer on the same pattern

- **Do:** build a root image holding PID 1 and a static `index-server`. Add what the guest lacks: a writable data volume, network on by default, signal forwarding in PID 1, several vCPUs.
- **Pass:** the server answers the same requests with the same bytes as the current VM, over a fixed set of lookups and range reads. SIGHUP reload and a publish under lock both work.
- **Measure:** image size, start to first answered request, resident memory at idle.
- **Depends on:** nothing in spike 1. It can use the stock kernel first.

## 3. Bun on a Linux-compatible unikernel

Run only if spike 1 leaves a gap worth closing.

- **Do first, on paper:** check current documentation for the three candidates in [directions.md](directions.md) against the measured requirements in [bun-port.md](bun-port.md). Drop any that lacks Cloud Hypervisor boot or a needed system call.
- **Then:** boot the unmodified Bun binary with `hello.js` on the survivor.
- **Pass, stage one:** hello prints. **Stage two:** the whole workload corpus prints the same lines as on Linux. **Stage three:** launch-to-hello beats the spike 1 kernel by more than the noise floor.
- **Stop at the first failed stage** and record which system call or device was missing.
- **Open design point:** where the boot agent's duties go when there is only one process.

### Result, December 10, 2026

Run out of order, before spike 1, on Nanos. All three stages were reached; the write-up and the limits are in [unikernel/nanos/README.md](../../../unikernel/nanos/README.md).

- **Stage one:** hello printed on QEMU with stock Nanos, and on Cloud Hypervisor after two boot fixes.
- **Stage two:** eight of nine corpus programs print the same lines as on Linux. `fstree` differs in permission bits and in three files that exist only on Linux.
- **Stage three:** hello at 48.3 ms against 98.3 ms on the Linux guest, 18 of 18 pairs, against a 6.9% noise floor. The comparison was with the stock Mjolnir kernel, not the spike 1 kernel this stage names.
- **Gate:** rejected. Hypervisor peak memory rose 24% against a 5% limit.
- **Cost:** seven Nanos patches, including a new virtio-pmem driver. The boot agent question is still open.

## Not proposed

Native unikernel, bare-metal and microkernel work. See [directions.md](directions.md) for why. Reopen if a new workload appears that is a small static binary with plain socket I/O.
