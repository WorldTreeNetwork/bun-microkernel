---
name: verified-improvement
description: Run a verified self-improvement loop on a measurable property of a project (speed, latency, memory, size, cost). Profile to pick the target, change one thing, show with real runs and a Lean proof that behavior is preserved, beat a paired benchmark gate above the measured noise floor, promote only on a pass, and chart the result. Use this whenever the user asks to optimize, speed up, shrink, or "improve something measurable", to run "the loop" or "another loop", to prove an optimization is safe or equivalent, to benchmark a candidate against a baseline, or to decide whether a performance change should become the default, even if they never mention Lean, proofs, or verification.
---

# Verified improvement loop

An optimization is only worth keeping if two things are true: the system still does what it
did, and it is measurably better. This loop makes both claims checkable and leaves evidence
a reviewer can re-run. One pass changes one thing.

The loop's stages, in order:

| Stage | Question it answers |
| --- | --- |
| attribution | Where does the time (or memory, or bytes) actually go? |
| differential | Do reference and candidate behave the same on real runs? |
| mutation | Would the checker have caught a difference? |
| proof | What does equality of the observation guarantee, for all inputs? |
| benchmark | Is the candidate better by more than this host's noise? |
| promote | Make the candidate the default, only after everything passed. |

`scripts/run.py` executes these from a JSON manifest and writes one JSON report.
`scripts/paired_gate.py` is the benchmark. `scripts/chart.py` draws the report.
If the repository already has its own runner and adapters (for example `verified-opt/` and
`verification/`), use and extend those instead of the bundled copies.

## 1. Choose the target by measuring, not guessing

Profile the reference first and split the metric into phases. Rank candidates by the share
of the budget they attack. The largest phase is usually not the one you would have guessed,
and a candidate aimed at a 3% phase cannot produce a result that clears the noise floor.

Record the profile as the report's `attribution` stage. It is the answer to "why this
candidate" for anyone reading the evidence later.

Quick exploratory runs are fine and useful here. Say in the write-up that they happened.

### Know when to stop

Each accepted pass removes the largest phase, so the next candidate is smaller while the
host's noise stays the same. Before building a target, compare the best remaining
candidate's expected gain with the noise floor of recent runs on this host:

- If the expected gain is below the noise floor, the gate will reject it even when the
  gain is real. Do not spend a pass finding that out. Tell the user the loop has reached
  diminishing returns and give the ranked list of what is left, with sizes.
- A rejection where most pairs won but the median stayed under the noise floor is the
  same signal after the fact. Two in a row means stop and ask, not try a third.
- Do not bundle several unproven small changes to clear the floor. A bundle hides which
  parts did nothing and which removed a feature for no gain.

The ways forward belong to the user, because each changes what the evidence means: a
quieter host, a lower-noise instrument for that class of change (for example the system's
own internal timestamps) written into the gate, a different metric, or stopping. Also
say what is outside the project's reach (a fixed cost inside a dependency, a rebuild of
something pinned), so "nothing left here" is not mistaken for "nothing left".

## 2. Fix the claim before measuring

Write down three things before the recorded run:

- **The observable.** What "behaves the same" means: output bytes, program console lines,
  a file tree listing, return values and errors. Name what is deliberately outside it
  (timestamps, log noise, resource limits).
- **The reference.** Pin it by digest or revision. If the workload itself has to change
  (new test programs, a new build), re-pin the baseline as an explicit, stated step. The
  runner should refuse a reference that does not match the pin.
- **The gate.** Put it in the manifest's `gate` object, not in adapter code, so the
  threshold is reviewed with the target and copied into the report. Typical:
  `{"rounds": 18, "min_wins": 14, "min_gain_percent": 5}` plus guard limits.

If you set the gate after seeing exploratory numbers, the gate is not blind. That is
acceptable, but report it in plain words, including what the exploration showed.

## 3. Differential: real runs over a workload corpus

Run reference and candidate for real and compare the observable with the checker.

- Use several workloads, not one happy path. Cover ordinary output, file writes, timing
  order, a nonzero exit, and a crash or signal. A corpus program that prints a digest of
  everything it can see (every file's type, mode, owner, hash) is a strong whole-system
  comparison.
- Keep workload output deterministic: print order and results, not durations or addresses.
- Check side effects the claim covers (for example, that an input image's digest is
  unchanged after runs that write).
- Keep the output of every benchmark run and check all of them too. Those runs happen
  anyway, and they multiply the evidence for free.

## 4. Mutation: prove the checker can fail

A checker that always says "equal" passes every differential. Feed it a known-bad candidate
and require the specific rejection:

- a recorded output with one byte changed, and
- where possible, a real run of a deliberately corrupted artifact, so the whole path from
  artifact to verdict is exercised.

A missing tool or a crash counts as a failed mutation stage, not a detected mutation.

## 5. Proof: state exactly what it covers

Write the checker in Lean so the code that compares the runs is the code the theorem is
about. Compile with `-DwarningAsError=true` and guard each theorem's axiom list with
`#guard_msgs in #print axioms`, so a `sorry` or an unexpected axiom fails the stage.

Useful theorem shapes are in `references/lean-patterns.md`, with working files in `assets/`.

Be honest about the proof's weight. "Accepted pairs agree on anything computed from the
observation" is nearly a restatement of equality; in that case the evidence sits on the
differential stage, and the write-up should say so. The proof carries real weight when the
candidate changes logic (a rewritten function, parser, packer), where a `∀ input` theorem
covers cases no test corpus reaches. Say what links the proved definitions to the code
that runs in production, and what evidence that link has.

Lean's standard library changes between releases. When an API is missing, look it up or
try it; do not guess. Pin the toolchain version in the manifest.

## 6. Benchmark: interleave, measure the noise, guard other metrics

Hosts drift. In one session the same reference measured 540 ms and later 195 ms, and an
apparent 2× win from CPU pinning disappeared once runs were interleaved. So:

- **Interleave.** Each round runs reference, reference, candidate in a balanced shuffled
  order. `paired_gate.py` does this.
- **Noise floor.** The two reference runs of each round give the spread of "no change".
  The candidate's median paired improvement must reach the larger of the gate's
  `min_gain_percent` and twice the median absolute reference-vs-reference difference.
- **Wins.** Require most pairs to win, so one fast outlier cannot carry the median.
- **Guards.** Record at least one cost metric besides the target (memory, total run time,
  size) and set a regression limit, so a win on one metric cannot hide a loss on another.
- **Cost checks.** Not every pass is a gain. When a change adds something required
  (an agent, a safety check), gate it on a maximum regression instead of a minimum
  gain, and still run every other stage. Report the cost as a range if the noise floor
  is larger than the measured cost.
- **Compare within a run only.** Do not chain percentages or subtract medians across runs
  made at different times.
- Put a timeout on every run. A failing variant can hang or loop forever.

Benchmark the exact artifacts the differential checked.

## 7. Promote through the runner, then re-check old decisions

Make "the default" a small tracked file that the `promote` command rewrites, and run it
with `run.py --promote`, which reaches that stage only if every earlier stage passed. Do
not edit the default by hand before the gate has run.

A promotion changes the baseline every earlier verdict was measured against. Re-run the
other targets with `--benchmark` and keep the reports. Earlier rejections sometimes
reverse and earlier wins sometimes shrink.

## 8. Report, and always show the chart

After every pass, accepted or rejected:

1. Generate the chart with `scripts/chart.py REPORT.json OUT.html` and show it to the user
   inline if the environment can render HTML; otherwise give the path.
2. Lead the summary with the decision and the paired result (wins, median improvement,
   noise floor), then the before and after medians from that one run.
3. State what the evidence covers and what it does not: workloads run, what the observable
   ignores, behavior differences outside the claim, whether the gate was blind.
4. Report failures plainly. A rejected candidate with a clean report is a successful loop.
5. If the project keeps headline numbers (a README stats section), update them from the
   recorded run.

Then name the next largest phase from the candidate's own profile, with its expected gain
next to the noise floor just measured. That is the next loop, unless the comparison says
to stop (see "Know when to stop").

## Using the bundled tools

Manifest (all paths are relative to the manifest's directory; each command is an argv
array, so wrap pipelines in a small adapter script):

```json
{
  "version": 1,
  "target": "short-name-for-this-comparison",
  "claim": "One or two sentences: what is equal, and what promotion requires.",
  "gate": {"rounds": 18, "min_wins": 14, "min_gain_percent": 5},
  "commands": {
    "prepare": ["python3", "adapter.py", "prepare"],
    "attribution": ["python3", "adapter.py", "attribution"],
    "differential": ["python3", "adapter.py", "differential"],
    "mutation": ["python3", "adapter.py", "mutation"],
    "proof": ["lean", "+leanprover/lean4:v4.35.0", "-DwarningAsError=true", "Check.lean"],
    "benchmark": ["python3", "adapter.py", "benchmark"],
    "promote": ["python3", "adapter.py", "promote"]
  }
}
```

`differential`, `mutation`, and `proof` are required; the rest are optional. Stages share a
fresh temporary directory in `VERIFY_WORK` and receive the gate as JSON in `VERIFY_GATE`.

```sh
python3 scripts/run.py target.json --attribute --benchmark > report.json   # evidence only
python3 scripts/run.py target.json --attribute --promote > report.json     # and promote on a pass
python3 scripts/chart.py report.json report.html
```

For a benchmark stage, when the metric is a command's wall time or a number it prints:

```sh
python3 scripts/paired_gate.py --reference './run-old.sh' --candidate './run-new.sh' \
  --names old new --label 'request latency'
python3 scripts/paired_gate.py --reference CMD --candidate CMD \
  --metric-regex 'peak_rss_kb=(\d+)' --unit kB --label 'peak memory'
```

Lower is better. For a custom benchmark, print the same sample lines
(`<round> <ref-a|ref-b|cand> <name>: <value> <unit>`) and summary lines and `chart.py`
will still read the report.

`assets/example/` is a complete runnable target (a Python function, its Lean port, a
`∀ n` equivalence theorem, and a rejected wrong rewrite). Copy it as a starting point.
`references/case-studies.md` has three real passes of this loop, one of them a rejection,
with what each taught.
