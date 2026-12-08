# Portable verified-optimization harness

Use this directory to carry an executable reference, an optimized candidate, and evidence for a specific equivalence claim into another repository. The Python runner calls the repository’s adapters. The worked example uses Lean 4.35.0 via elan. A new target can use any language for the original and any proof checker with a command-line interface.

## Try it in a clean directory

Copy `verified-opt/` and the repository’s MIT `LICENSE` into a scratch directory. From that directory run:

```sh
elan toolchain install leanprover/lean4:v4.35.0
python3 verified-opt/run.py verified-opt/example/target.json > evidence.json
```

The example compares two executable Lean functions with a Python program on 35 deterministic natural-number inputs. One Lean function ports the reference loop. The other computes the square directly. The same corpus exposes a deliberately wrong result at zero. Lean then checks the equivalence theorem for **every** natural number and checks its expected axiom list. The correspondence between Python and Lean has sampled evidence. The example makes no wall-clock speed claim.

## Bring a real target

1. Pick an observable and its input domain. Examples include return values and errors for a total parser, or the decoded bytes of an image. Record which effects belong to the claim. For a CLI, decide whether stdout, stderr, and the exit status matter.
2. Freeze the original source revision or a known-good artifact digest. Run the original implementation as an independent oracle. When migrating into Lean, compare the executable port with the original on ordinary cases, boundaries, and previously failing cases. Keep the corpus or its generator seed.
3. Implement the rewrite and state the theorem against the reference. Review its quantifiers, hypotheses, definitions, and allowed axioms. Connect the checked definitions to the code that actually runs. If a separate native implementation remains in production, document and test that correspondence.
4. Copy the [example manifest](example/target.json) beside your adapter files. Set the target, claim, and argument vectors below. A proof backend change usually touches the proof command, theorem files, and executable-port adapters. The runner has no Lean, Bun, or hypervisor dependency.
5. For a latency claim, benchmark the same reference and candidate you verified on the actual workload. Save individual samples, units, host details, and the revision alongside the JSON report. Stage duration includes tool startup and is for diagnostics.

| Stage | Adapter contract |
| --- | --- |
| `prepare` (optional) | Build or snapshot inputs, validate reference identity, and place intermediates under `VERIFY_WORK`. |
| `attribution` (optional) | Measure where the reference spends its time, so the report shows why this candidate was chosen. Runs only with `--attribute`. |
| `differential` | Run the reference and candidate/port on common inputs, compare the declared observables, and fail on mismatch. |
| `mutation` | Exercise the same comparison with a known-bad candidate. Return success only after detecting the intended discrepancy. A missing tool or crash is a failed check. |
| `proof` | Invoke the pinned prover and check the named statement and assumptions. With Lean, enable warnings as errors and guard the theorem’s axiom list. |
| `benchmark` (optional) | Measure the checked pair, apply the manifest's `gate`, and print results. Runs only with `--benchmark` or `--promote`. |
| `promote` (optional) | Make the candidate the default. Runs only with `--promote`, and only after every earlier stage, including the benchmark, has passed. |

Commands execute in the stage order listed in the table, with the manifest’s parent as their working directory. Each run gets a fresh temporary `VERIFY_WORK` shared across its stages. All argument vectors are executed directly. Use a small adapter script for pipelines. The runner stops on the first failed command, returns a nonzero status, and prints a JSON report with the declared claim, commands, exit codes, durations, and captured output. The report also records the manifest's SHA-256 and the `git describe --always --dirty` revision when there is one.

A manifest may carry a `gate` object. The runner copies it into the report and passes it to every stage as JSON in `VERIFY_GATE`. The acceptance rule is then part of the reviewed target, and the adapter has no threshold of its own. It executes trusted repository code. Review the manifest and its adapters along with the theorem.

## This repository’s boot target

From the repository root on the configured Mjolnir host, with Python 3.11+, elan, and the build prerequisites:

```sh
sh scripts/build.sh
python3 verified-opt/run.py verification/boot.json --benchmark > out/verified-boot.json
```

Omit `--benchmark` for an archive-only check. The target snapshots both images, validates the decoded gzip archive against the recorded **pre-optimization** SHA-256, checks the raw image with Lean, and flips one byte in a private copy to exercise rejection. The optional benchmark boots the same snapshots. The baseline is specific to the original hello program, Bun build, and guest libraries. For a different workload or toolchain, establish its baseline from the reviewed reference before changing the candidate.

## Relationship to Aqueduct

As of December 4, 2026, we could verify the authors’ project page and paper, but could not locate a public release of their migration framework through those sources or GitHub searches. This is an independent implementation of selected steps. Migration, theorem selection, and review are manual. If an upstream tool becomes available, its port generation and differential checks can be called by an adapter, with its version recorded in the evidence. [Project site](https://aqueduct.verina.io/) · [Paper](https://arxiv.org/abs/2610.30188)

### Exercise the promotion decision

The [fast Zstandard target](../verification/fast-zstd.json) compares a new encoding against the current raw image. On the same host, with the example already built and `zstd` installed, run:

```sh
python3 verified-opt/run.py verification/fast-zstd.json --benchmark > out/fast-zstd.json
```

The adapter encodes the pinned raw archive with `zstd --fast=5`, decodes it for the Lean comparison, and exercises the checker on a one-byte mutation. The benchmark uses the original encoded candidate for every boot. After one warm-up per image, it runs 16 pairs with reference-first and candidate-first order equally represented and shuffled with seed 0. Each VM must print the Bun hello and exit successfully. For each pair, improvement is `100 × (raw_ms − candidate_ms) / raw_ms`. Promotion required a positive improvement in at least 12 pairs and a median improvement of at least 5%. The target now uses the 18-round gate described below. A timing rejection leaves all samples and earlier stage results in the report and makes the command exit nonzero. The runner records the decision; changing the launcher is a separate repository edit.

In the [December 4 run](../benchmarks/mjolnir-fast-zstd.json) on the Ryzen 5 5500U host, all archive checks passed. The candidate won 7 of 16 pairs with a median paired improvement of −0.58%, so raw cpio remains the default.

### A promoted change: the quiet kernel console

The [quiet console target](../verification/quiet-console.json) keeps the image fixed and changes the kernel command line. Its observable is the guest program's console output, so the [checker](../verification/Console.lean) compares serial logs from real boots after dropping kernel records. The mutation stage changes one byte of the hello line and, separately, removes that line. The benchmark passes both command lines explicitly, so the reference stays verbose after the launcher default changes. The gate for that run was 12 of 16 paired wins and a 20% median improvement.

```sh
python3 verified-opt/run.py verification/quiet-console.json --benchmark > out/quiet-console.json
```

In the [December 4 run](../benchmarks/mjolnir-quiet-console.json), the candidate won 16 of 16 pairs with a median paired improvement of 41.49%, and `quiet` became the launcher default.

### The improved loop: attribution, noise floor, guards, promotion

The [pmem root target](../verification/pmem-root.json) uses every stage.

```sh
python3 verified-opt/run.py verification/pmem-root.json --attribute --promote > out/pmem-root.json
```

- **Attribution:** `scripts/bench-boot.py --profile` splits launch-to-Bun time into launch to kernel entry, kernel entry to PID 1, and PID 1 to the Bun hello. On the initramfs reference the kernel phase held about two thirds of the time and included unpacking the 110 MiB archive, and loading that archive dominated the phase before it. That chose the candidate.
- **Noise floor:** each of the 18 rounds boots the reference twice and the candidate once, with all six orders used three times and shuffled with seed 0. The improvement of each pair is measured against the first reference boot. The noise floor is twice the median absolute difference between the two reference boots. The candidate's median improvement must reach the manifest's `min_gain_percent` or the noise floor, whichever is larger, and win `min_wins` pairs.
- **Guards:** every boot also records launch-to-exit time and the hypervisor's peak resident memory. `max_exit_regression_percent` and `max_rss_regression_percent` reject a candidate whose median is worse than the reference by more than that. Without a limit the change is recorded only.
- **Cost checks:** when a candidate adds something the system needs, such as a guest agent, set `max_ready_regression_percent` instead of a gain. The candidate's median paired change may then be at most that much slower; `min_wins` and `min_gain_percent` are ignored, and the noise floor is reported but not required. Say in the write-up when the noise floor exceeds the measured cost, because the figure is then imprecise.
- **Evidence from every boot:** the benchmark keeps each measured boot's serial log, and the adapter runs the console checker over all of them.
- **Workload corpus:** the differential boots six programs on both roots, selected with the launcher's `APP` setting.
- **Promotion:** the adapter's `promote` command rewrites `scripts/defaults.sh`. The runner calls it only on a full pass.
- **Chart:** `python3 scripts/chart-report.py out/pmem-root.json out/pmem-root.html` draws every measured boot of both variants from the report, with the medians, gate result, and guards. It works on accepted and rejected runs.
- **Re-check:** after a promotion, re-run the other targets with `--benchmark`. The [December 4 results](../benchmarks/recheck) are in the repository.

`--pin CPUS` runs the hypervisor under `taskset`. On this host it made no measurable difference once runs were interleaved, so no target uses it.

In the [December 4 run](../benchmarks/mjolnir-pmem-root.json), the candidate won 18 of 18 pairs with a median paired improvement of 30.45% against a 9.21% noise floor, and the pmem root became the launcher default.

### A second pass with the improved loop: skipping unused kernel initcalls

The [initcall target](../verification/initcall-trim.json) shows how attribution can go below the coarse phase profile. Its `attribution` stage boots a [probe](../verification/initcall_probe.c) with `initcall_debug` and reports per-initcall timings. Its candidate is a list of initcalls to skip. A behavior change in an area the corpus did not cover (randomness and clocks) meant adding a workload first, which re-pinned the baseline. The differential also rejects any kernel warning or error the reference never printed, because the console checker ignores kernel records. In the [December 4 run](../benchmarks/mjolnir-initcall-trim.json) the candidate won 18 of 18 pairs with a 21.30% median improvement against a 6.39% noise floor and was promoted. [Re-checks](../benchmarks/recheck-2) of the four earlier targets kept every decision.
