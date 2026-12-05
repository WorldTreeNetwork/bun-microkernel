"""Interleaved reference/reference/candidate benchmark with a measured noise floor.

Each round runs the reference twice and the candidate once, in all six orders equally
often (shuffled with seed 0). The spread between the two reference runs is the noise
floor the candidate must clear. Lower is better.

By default the metric is each command's wall time in milliseconds. With --metric-regex,
the metric is the first capture group matched in the command's stdout (a number).
A command that exits nonzero fails the whole run: a broken variant has no timing.

usage: paired_gate.py --reference 'CMD' --candidate 'CMD' [--gate JSON] [--label TEXT]
       gate keys: rounds (multiple of 6), min_wins, min_gain_percent
       Reads VERIFY_GATE from the environment when --gate is absent.
"""
import argparse
import itertools
import json
import os
import random
import re
import statistics
import subprocess
import sys
import time

DEFAULT_GATE = {"rounds": 18, "min_wins": 14, "min_gain_percent": 5}


def measure(command, pattern):
    start = time.monotonic_ns()
    run = subprocess.run(command, shell=True, stdout=subprocess.PIPE, text=True)
    elapsed = (time.monotonic_ns() - start) / 1e6
    if run.returncode:
        sys.exit(f"command failed with {run.returncode}: {command}")
    if pattern is None:
        return elapsed
    match = re.search(pattern, run.stdout)
    if not match:
        sys.exit(f"metric pattern not found in output of: {command}")
    return float(match[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--gate", type=json.loads)
    parser.add_argument("--metric-regex")
    parser.add_argument("--unit", default="ms")
    parser.add_argument("--label", default="wall time")
    parser.add_argument("--names", nargs=2, default=["reference", "candidate"])
    args = parser.parse_args()
    gate = {**DEFAULT_GATE, **(args.gate or json.loads(os.environ.get("VERIFY_GATE") or "{}"))}
    if gate["rounds"] % 6:
        parser.error("rounds must be a multiple of 6 so every order is used equally")
    ref_name, cand_name = args.names
    slots = (("ref-a", ref_name, args.reference), ("ref-b", ref_name, args.reference),
             ("cand", cand_name, args.candidate))
    orders = list(itertools.permutations(slots)) * (gate["rounds"] // 6)
    random.Random(0).shuffle(orders)
    print(f"Metric: {args.label} ({args.unit}), lower is better")
    for command in (args.reference, args.candidate):  # one warm-up each
        measure(command, args.metric_regex)
    samples = {slot: [] for slot, _, _ in slots}
    for i, order in enumerate(orders):
        for slot, name, command in order:
            value = measure(command, args.metric_regex)
            samples[slot].append(value)
            print(f"{i + 1} {slot} {name}: {value:.1f} {args.unit}", flush=True)
    for slot, name, _ in slots:
        v = samples[slot]
        print(f"{slot} {name}: median {statistics.median(v):.1f} {args.unit} "
              f"(range {min(v):.1f}–{max(v):.1f})")

    def gains(slot):
        return [100 * (a - b) / a for a, b in zip(samples["ref-a"], samples[slot])]

    same, changed = gains("ref-b"), gains("cand")
    noise = 2 * statistics.median(abs(g) for g in same)
    required = max(gate["min_gain_percent"], noise)
    wins, gain = sum(g > 0 for g in changed), statistics.median(changed)
    print(f"Reference against itself: median paired difference {statistics.median(same):.2f}%, "
          f"noise floor {noise:.2f}% (twice the median absolute difference)")
    print(f"Candidate won {wins}/{len(changed)} pairs (need {gate['min_wins']}); median paired "
          f"improvement {gain:.2f}% (need {required:.2f}%)")
    if wins < gate["min_wins"] or gain < required:
        sys.exit("Gate rejected candidate")
    print("Gate accepted candidate")


if __name__ == "__main__":
    main()
