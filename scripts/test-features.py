#!/usr/bin/env python3
"""Show that each rule in kernel/features.toml is real, with boots that break it.

For every feature with a `witness`, build a kernel without those options and run the
feature's boot check: the unchanged kernel must pass it and the mutant must fail it.
For every `forbid` word, boot the unchanged kernel with the word and require the same.
The unchanged kernel is first rebuilt in an empty directory and must come out
byte-identical to the launcher's kernel.

Takes about ten minutes. The network check needs `sudo -n` for a TAP device and is
skipped without it. Writes benchmarks/feature-table.json.
"""
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import features

ROOT = features.ROOT
WORK = ROOT / "out/kernel/feature-test"
BUILD = WORK / "build"
REPORT = ROOT / "benchmarks/feature-table.json"
SUDO = subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0


def boot(kernel, name, **settings):
    """Boot through the launcher; return the serial log, empty if the boot hung."""
    serial = WORK / f"{name}.log"
    serial.unlink(missing_ok=True)
    env = dict(os.environ, KERNEL=str(kernel), SERIAL=str(serial), AGENT_VSOCK="", **settings)
    try:
        subprocess.run(["sh", "scripts/boot.sh"], cwd=ROOT, env=env, timeout=15,
                       capture_output=True)
    except subprocess.TimeoutExpired:
        pass
    return serial.read_text(errors="replace") if serial.exists() else ""


def ran_hello(log):
    lines = log.splitlines()
    return (any(line.startswith("bun-microkernel: hello ") for line in lines)
            and "bun-microkernel: exit 0" in lines)


def hello(kernel, name):
    return ran_hello(boot(kernel, name))


def hello_initramfs(kernel, name):
    return ran_hello(boot(kernel, name, ROOT_MODE="initramfs"))


def two_cpus(kernel, name):
    """The kernel's own log must report the second virtual CPU."""
    verbose = features.default_cmdline(TABLE, "pmem-root").replace(" quiet", "")
    log = boot(kernel, name, CPUS="2", CMDLINE=verbose)
    return "Brought up 1 node, 2 CPUs" in log and ran_hello(log)


def environment(kernel, name, *flags):
    run = subprocess.run([sys.executable, "scripts/check-env.py", *flags], cwd=ROOT,
                         env=dict(os.environ, KERNEL=str(kernel)), capture_output=True, text=True)
    (WORK / f"{name}.txt").write_text(run.stdout + run.stderr)
    return run.returncode == 0 and run.stdout.splitlines()[-1:] == ["0 failed"]


def network(kernel, name):
    return environment(kernel, name, "--net")


# The real boot check for each feature that has a witness.
CHECKS = {
    "serial-console": (hello, "the program's lines reach the console"),
    "pvh-boot": (hello, "the hypervisor loads the kernel and the program runs"),
    "cpus": (two_cpus, "the kernel log reports two CPUs on a two-vCPU boot"),
    "pmem-root": (hello, "the program runs from the pmem root"),
    "initramfs-root": (hello_initramfs, "the program runs from the initramfs root"),
    "network": (network, "ip= configures the network and DNS servers reach the program"),
    "vsock": (environment, "the program's environment arrives over vsock"),
}


def build(name, without=()):
    fragment = WORK / f"{name}.config"
    fragment.write_text(features.fragment(TABLE, without))
    kernel = WORK / f"vmlinux-{name}"
    run = subprocess.run(["sh", "scripts/build-kernel.sh", fragment, kernel], cwd=ROOT,
                         env=dict(os.environ, KERNEL_BUILD=str(BUILD)), capture_output=True,
                         text=True)
    if run.returncode:
        sys.exit(f"{name}: kernel build failed:\n{run.stdout[-2000:]}{run.stderr[-2000:]}")
    return kernel


def main():
    global TABLE
    TABLE = features.load()
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    launcher = ROOT / features.defaults()["KERNEL_DEFAULT"]
    results, failed = [], False

    def record(feature, rule, control, mutant, check):
        nonlocal failed
        ok = control and not mutant
        failed |= not ok
        results.append({"feature": feature, "rule": rule, "check": check,
                        "unchanged_kernel_passes": control, "broken_boot_fails": not mutant,
                        "ok": ok})
        print(f"{'ok  ' if ok else 'FAIL'} {feature}: {rule}: unchanged kernel "
              f"{'passes' if control else 'FAILS'}, broken boot "
              f"{'fails' if not mutant else 'PASSES'} ({check})", flush=True)

    control = build("control")
    same = features.sha256(control) == features.sha256(launcher)
    failed |= not same
    print(f"{'ok  ' if same else 'FAIL'} a build in an empty directory is "
          f"{'byte-identical to' if same else 'DIFFERENT from'} {launcher.name} "
          f"(sha256 {features.sha256(control)})", flush=True)

    for name, feature in TABLE.items():
        if "witness" not in feature:
            continue
        check, meaning = CHECKS[name]
        if check is network and not SUDO:
            print(f"skip {name}: no passwordless sudo for a TAP device")
            results.append({"feature": name, "skipped": "no passwordless sudo"})
            continue
        passes = check(control, f"{name}-control")
        mutant = build(f"no-{name}", feature["witness"])
        record(name, "kernel without " + ", ".join(feature["witness"]), passes,
               check(mutant, f"{name}-mutant"), meaning)

    for name, feature in TABLE.items():
        for word in feature.get("forbid", []):
            log = boot(control, f"{name}-{word}", CMDLINE_EXTRA=word, FEATURE_OVERRIDE="1")
            record(name, f"command line with {word}", hello(control, f"{name}-plain"),
                   ran_hello(log), "the program's lines reach the console and the VM powers off")

    covered = {r["feature"] for r in results}
    uncovered = [n for n in TABLE if n not in covered]
    print(f"features with no rule to break (option lists only): {', '.join(uncovered)}")
    REPORT.write_text(json.dumps({
        "date": datetime.date.today().isoformat(),
        "kernel_sha256": features.sha256(launcher),
        "table_sha256": features.sha256(features.TABLE),
        "clean_rebuild_identical": same,
        "compiler": subprocess.run(["gcc", "--version"], capture_output=True,
                                   text=True).stdout.splitlines()[0],
        "results": results,
        "features_without_a_rule": uncovered,
    }, indent=2) + "\n")
    print(f"wrote {REPORT.relative_to(ROOT)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
