# Nanos production qualification, December 11, 2026

**Hold the production rollout.** The target in this repository is one short-lived Bun job per VM on a Mjolnir host. The stock Nanos launcher can run that job on a fresh image. Mjolnir still needs a way to launch the image, deliver each job's environment, observe readiness and classify its exit. A network service adds DNS configuration and a load target. A snapshot or a persistent volume adds a separate correctness requirement.

## What ran

One AMD Ryzen 5 5500U KVM host, Cloud Hypervisor v53.0, Bun 1.4.5, repository revision `158aa13`. Nanos kernel SHA-256 `410905693c23ec478793ad894becffbd2a5b42f4433fb9eeddf1a0c3f18efb18`, stock Nanos image `f05dca15438ef78e4ef16de1873db1883eb6ccf280aaa439ce6454fb5164ec8e`, minimal Linux kernel `4862aaec8a9130a6611a216993f219c851f2e3050da3bb780c322b6976d00ebe`.

| Check | Observation | What to do with it |
| --- | --- | --- |
| Paired boot gate, 18 rounds with two Linux references and one Nanos guest per round, agent disabled | Nanos won 16/18. Median paired gain 19.37% against a 25% requirement. Median VMM peak RSS 84.7 vs 75.8 MiB (+11.7%, limit +5%). Median exit 100.1 vs 121.9 ms. | The existing gate rejects this build on startup gain and memory. The previous 51% gain used the older Linux reference. Use the current baseline for a promotion decision. |
| Concurrent fresh starts | Four waves of eight 512 MiB, one-vCPU VMs using the same image. All 32 printed the hello and exit 0. Wall time through VMM exit ranged from 149 to 345 ms (median 201). | Demonstrates this burst size on one host. Measure the fleet's arrival rate and memory headroom with the real job. Peak RSS per VMM does not measure fleet-wide incremental memory. |
| Guest memory pressure | Hello passed at 128, 256, 384 and 512 MiB. Touching and checking 192 MiB passed at 384 and 512 MiB. At 128 and 256 MiB the serial log reported an out-of-memory page fill and signal 7. Cloud Hypervisor exited **zero** both times. | A supervisor using only the VMM exit code would mark failed jobs successful. Require a guest completion record, treat a missing record as a failure, and exercise retry limits. Size memory for the workload's measured high-water mark. |
| Private root writes and cold restart | The service wrote a marker, served traffic, and the host killed its VMM. The next boot saw no marker, handled traffic and shut down cleanly. The backing image digest stayed unchanged. | Qualifies disposable storage for this case. Work that needs acknowledged durable writes must use another storage path. |
| Existing feature regressions | Both guests passed all four launcher cases, including lock contention and final-owner close. | Keep these checks for each Bun, hypervisor or Nanos update. |
| Image rebuild | Two successive mkfs invocations with the same manifest, boot image, kernel and 2 MiB padding produced 130023424-byte images with SHA-256 prefixes `762709f5ec9d` and `fe6cd60fb0c0`. | Promote and retain the exact tested kernel/image pair by digest. Investigate reproducibility before using a rebuild as a rollback. |

[Raw paired boot measurements](../../benchmarks/nanos-vs-minimal-linux.txt)

## Service test

A disposable image adds a small Bun HTTP echo service and a test certificate. The harness attaches a TAP inside a private network namespace with no external route. Cloud Hypervisor and the DNS and HTTPS fixtures run as the invoking user. The guest rejects the untrusted certificate and fetches the expected body after receiving the test CA. The client checks every response against a distinct 8,196-byte request body. Sixteen client threads reuse HTTP connections. These checks use direct hypervisor device arguments. The stock Nanos launcher still has no network option.

The two-vCPU, 512 MiB run returned all **335,616** bodies correctly over a 60-second load interval, with client-observed p99 of **10.2 ms** and a clean guest exit. Each of the two one-vCPU runs returned 256 correct bodies. One ended with a forced VMM stop and the other with an orderly shutdown. The fourth boot below also served 256 correct bodies.

**DNS was the difference between an IP-only smoke test and a usable service.** With the shipped resolver configuration, Bun reported `127.0.0.1`. A resolver explicitly aimed at the host returned the fixture address, while ordinary `fetch("https://service.test:8443/")` timed out after three seconds on all three boots. A fourth image included `/etc/resolv.conf` pointing at that same host. The ordinary hostname fetch then succeeded, with certificate and response verification enabled. Supply deployment-specific resolver configuration and test the actual upstream hostnames and CA chain.

The first load driver opened one TCP connection per request and exhausted the host client's ephemeral ports (`EADDRNOTAVAIL`). The recorded run used 16 requests per connection. It measures short-run HTTP behavior on this host; it cannot establish multi-hour memory stability, behavior behind a real load balancer or peak production capacity.

## Before a production canary

1. **Run the actual job through Mjolnir.** Exercise image selection, per-job environment delivery, readiness, deadline/cancellation, and guest exit or signal collection. Compare outputs against Linux. Verify that a failed start can be retried on the pinned Linux image without duplicating a job that already committed work.
2. **Qualify the deployment profile.** For fresh, disposable jobs, enforce fresh boot and private writes in the host configuration. If restore is required, verify fresh entropy, wall clock and generation identity before readiness, including Bun's userspace RNG. If durable writes are required, the current pmem driver cannot supply them. It acknowledges flush requests without persisting them.
3. **Set service and capacity targets before the next run.** Replay representative traffic with production DNS, trust roots, timeouts and connection lifetimes on the target hosts. Measure p99 latency, job failure rate, queueing, host memory and sustained density against Linux over the expected service lifetime. Repeat node loss and rollback with the real supervisor.
4. **Establish ownership for isolation and updates.** Identify who reviews and maintains the eight kernel patches and ships security fixes. Validate host isolation and tenant assumptions for the intended workload. The current hardening comparison is a source review. The service test does not exercise tenant separation.

## Repeat

Build the images using the commands in the [port README](README.md), and build the Linux comparison image with `sh scripts/build.sh`. Run these commands from the repository root. The service test requires `dnsmasq`, OpenSSL, iproute2, util-linux and passwordless sudo for creating a private network namespace and TAP. The capacity test uses only the ordinary launcher. Both exit nonzero for a failed case and retain serial logs in `out/readiness/`.

```sh
python3 scripts/test-features.py --behaviors both
python3 unikernel/nanos/tests/capacity.py
python3 unikernel/nanos/tests/service.py
cat out/rootfs.ext4 out/nanos/bun.img >/dev/null
python3 scripts/bench-boot.py --paired-gate \
  --gate '{"min_gain_percent":25,"max_exit_regression_percent":5,"max_rss_regression_percent":5}' \
  --variant linux AGENT_VSOCK= --variant nanos LAUNCHER=unikernel/nanos/boot.sh
```
