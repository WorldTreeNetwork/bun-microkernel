"""Time the normal launcher through the bundled Bun example's first serial line.

Plain mode shuffles the variants in every round. --paired-gate boots the reference twice
and the candidate once per round, so the reference-against-itself spread sets the noise
floor the candidate has to clear. --profile prints where each variant's time goes.
"""
import argparse
import itertools
import json
import os
from pathlib import Path
import random
import re
import signal
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
HELLO = re.compile(rb"^bun-microkernel: hello sum=10 bun=[^\r\n]+\r?$", re.M)
PID1 = re.compile(rb"^bun-microkernel: init\r?$", re.M)
KERNEL_ENTRY = b"Kernel code 0x40"  # Mjolnir's kernel writes this to the debug port on entry
DEFAULT_GATE = {"rounds": 18, "min_wins": 14, "min_gain_percent": 5}


def read(path):
    return path.read_bytes() if path.exists() else b""


def boot(env, directory, pin=None, keep=None):
    """Boot once. Return milliseconds from launch to each milestone, and the VMM's peak RSS."""
    serial, vmm = directory / "serial.log", directory / "vmm.log"
    serial.unlink(missing_ok=True)
    # A variant may name another launcher with the same contract as scripts/boot.sh:
    # it execs the hypervisor and writes the guest's serial output to $SERIAL.
    env = dict(env)
    argv = ["sh", env.pop("LAUNCHER", "scripts/boot.sh")]
    if pin:
        argv = ["taskset", "-c", pin, *argv]
    marks = {}
    with vmm.open("wb") as vmm_out:
        start = time.monotonic_ns()
        deadline = start + 20_000_000_000
        # boot.sh execs the hypervisor, so this pid's rusage is the hypervisor's.
        proc = subprocess.Popen(argv, cwd=ROOT, env=dict(os.environ, SERIAL=str(serial), **env),
                                start_new_session=True, stderr=vmm_out)

    def look(final=False):
        now = (time.monotonic_ns() - start) / 1e6
        log = read(serial)
        whole = log if final else log[:log.rfind(b"\n") + 1]
        if "kernel_ms" not in marks and KERNEL_ENTRY in read(vmm):
            marks["kernel_ms"] = now
        if "pid1_ms" not in marks and PID1.search(whole):
            marks["pid1_ms"] = now
        if "ready_ms" not in marks and HELLO.search(whole):
            marks["ready_ms"] = now
        return log

    log = b""
    try:
        while time.monotonic_ns() < deadline:
            log = look()
            pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
            if pid:
                marks["exit_ms"] = (time.monotonic_ns() - start) / 1e6
                proc.returncode = os.waitstatus_to_exitcode(status)
                # The last read might have preceded the final serial write.
                log = look(final=True)
                if (proc.returncode == 0 and "ready_ms" in marks and
                        b"bun-microkernel: exit 0" in log.splitlines()):
                    marks["rss_mib"] = usage.ru_maxrss / 1024
                    marks.setdefault("kernel_ms", float("nan"))
                    marks.setdefault("pid1_ms", marks["ready_ms"])
                    if keep:
                        keep.write_bytes(log)
                    return marks
                break
            time.sleep(0.001)
        raise RuntimeError(f"{env}: guest failed or timed out; {log[-500:]!r} {read(vmm)[-300:]!r}")
    finally:
        if proc.returncode is None:
            os.killpg(proc.pid, signal.SIGKILL)
            os.waitpid(proc.pid, 0)
            proc.returncode = -9


def median(samples, key):
    return statistics.median(s[key] for s in samples)


def profile(variants, rounds, tmp, pin):
    phases = (("launch to kernel entry", None, "kernel_ms"),
              ("kernel entry to pid 1", "kernel_ms", "pid1_ms"),
              ("pid 1 to Bun hello", "pid1_ms", "ready_ms"))
    for name, env in variants:
        boot(env, tmp, pin)
        samples = [boot(env, tmp, pin) for _ in range(rounds)]
        total = median(samples, "ready_ms")
        print(f"{name}: median launch to Bun hello {total:.1f} ms over {rounds} boots")
        for label, begin, end in phases:
            ms = statistics.median(s[end] - (s[begin] if begin else 0) for s in samples)
            print(f"  {label:<24} {ms:7.1f} ms  {100 * ms / total:5.1f}%")
        tail = statistics.median(s["exit_ms"] - s["ready_ms"] for s in samples)
        print(f"  {'Bun hello to VMM exit':<24} {tail:7.1f} ms  (after the measured interval)")
        print(f"  {'VMM peak RSS':<24} {median(samples, 'rss_mib'):7.1f} MiB")


def paired_gate(variants, gate, tmp, pin, logs):
    (ref_name, ref_env), (cand_name, cand_env) = variants
    slots = (("ref-a", ref_name, ref_env), ("ref-b", ref_name, ref_env),
             ("cand", cand_name, cand_env))
    orders = list(itertools.permutations(slots)) * (gate["rounds"] // 6)
    random.Random(0).shuffle(orders)
    for env in (ref_env, cand_env):
        boot(env, tmp, pin)
    samples = {slot: [] for slot, _, _ in slots}
    for i, order in enumerate(orders):
        for slot, name, env in order:
            keep = logs / f"{i + 1:02d}-{slot}.log" if logs else None
            s = boot(env, tmp, pin, keep)
            samples[slot].append(s)
            print(f"{i + 1} {slot} {name}: ready {s['ready_ms']:.1f} ms, exit {s['exit_ms']:.1f} ms, "
                  f"VMM peak RSS {s['rss_mib']:.1f} MiB", flush=True)
    for slot, name, _ in slots:
        ready = [s["ready_ms"] for s in samples[slot]]
        print(f"{slot} {name}: median ready {statistics.median(ready):.1f} ms "
              f"(range {min(ready):.1f}–{max(ready):.1f})")

    def gains(slot):
        return [100 * (a["ready_ms"] - b["ready_ms"]) / a["ready_ms"]
                for a, b in zip(samples["ref-a"], samples[slot])]

    same, changed = gains("ref-b"), gains("cand")
    noise = 2 * statistics.median(abs(g) for g in same)
    wins = sum(g > 0 for g in changed)
    gain = statistics.median(changed)
    print(f"Reference against itself: median paired difference {statistics.median(same):.2f}%, "
          f"noise floor {noise:.2f}% (twice the median absolute difference)")
    if "max_ready_regression_percent" in gate:
        # A cost check: the candidate adds a feature and may be slower, up to a stated limit.
        # The noise floor is reported, not required, because no gain is claimed.
        limit = gate["max_ready_regression_percent"]
        print(f"Candidate won {wins}/{len(changed)} pairs (cost check, no minimum); median paired "
              f"improvement {gain:.2f}% (need at least {-limit:.2f}%)")
        failed = gain < -limit
    else:
        required = max(gate["min_gain_percent"], noise)
        print(f"Candidate won {wins}/{len(changed)} pairs (need {gate['min_wins']}); median paired "
              f"improvement {gain:.2f}% (need {required:.2f}%)")
        failed = wins < gate["min_wins"] or gain < required
    for key, unit, limit in (("exit_ms", "ms", gate.get("max_exit_regression_percent")),
                             ("rss_mib", "MiB", gate.get("max_rss_regression_percent"))):
        ref, cand = median(samples["ref-a"], key), median(samples["cand"], key)
        change = 100 * (cand - ref) / ref
        rule = "recorded only" if limit is None else f"limit +{limit}%"
        print(f"Guard {key}: reference {ref:.1f} {unit}, candidate {cand:.1f} {unit}, "
              f"change {change:+.1f}% ({rule})")
        failed |= limit is not None and change > limit
    if failed:
        raise SystemExit("Gate rejected candidate")
    print("Gate accepted candidate")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("images", nargs="*", type=Path,
                        help="initramfs images, each booted with ROOT_MODE=initramfs")
    parser.add_argument("--variant", action="append", nargs="+", default=[],
                        metavar=("NAME", "KEY=VALUE"),
                        help="a named launcher environment, e.g. --variant pmem ROOT_MODE=pmem")
    parser.add_argument("--rounds", type=int, default=8)
    parser.add_argument("--paired-gate", action="store_true",
                        help="first variant is the reference, second the candidate")
    parser.add_argument("--gate", type=json.loads, default={}, metavar="JSON",
                        help=f"overrides for {json.dumps(DEFAULT_GATE)}; optional "
                             "max_exit_regression_percent and max_rss_regression_percent")
    parser.add_argument("--profile", action="store_true", help="print each variant's time budget")
    parser.add_argument("--pin", metavar="CPUS", help="taskset CPU list for the hypervisor")
    parser.add_argument("--logs", type=Path, help="keep every measured boot's serial log here")
    args = parser.parse_args()

    variants = [(p.name, {"ROOT_MODE": "initramfs", "INITRAMFS": str(p.resolve(strict=True))})
                for p in args.images]
    for name, *pairs in args.variant:
        if not all("=" in pair for pair in pairs):
            parser.error(f"--variant {name}: expected KEY=VALUE settings")
        variants.append((name, dict(pair.split("=", 1) for pair in pairs)))
    if not variants or args.rounds < 1:
        parser.error("need at least one image or --variant, and positive --rounds")
    gate = {**DEFAULT_GATE, **args.gate}
    if args.paired_gate and (len(variants) != 2 or variants[0][1] == variants[1][1]
                             or gate["rounds"] % 6):
        parser.error("--paired-gate needs two different variants and rounds divisible by 6")
    if args.logs:
        args.logs.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if args.profile:
            return profile(variants, args.rounds, tmp, args.pin)
        if args.paired_gate:
            return paired_gate(variants, gate, tmp, args.pin, args.logs)
        rng = random.Random(0)
        for _, env in variants:
            boot(env, tmp, args.pin)
        samples = {name: [] for name, _ in variants}
        order = variants.copy()
        for i in range(args.rounds):
            rng.shuffle(order)
            for name, env in order:
                keep = args.logs / f"{i + 1:02d}-{name}.log" if args.logs else None
                ms = boot(env, tmp, args.pin, keep)["ready_ms"]
                samples[name].append(ms)
                print(f"{i + 1} {name} {ms:.1f} ms", flush=True)
        for name, values in samples.items():
            print(f"{name}: median {statistics.median(values):.1f} ms "
                  f"(range {min(values):.1f}–{max(values):.1f})")


if __name__ == "__main__":
    main()
