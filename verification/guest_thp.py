"""Guest RAM without transparent huge pages (thp=off) against the hypervisor's default.

Only the launcher's --memory option differs; both sides boot the same pinned image. With
thp=on the host allocates 2 MiB pages for guest RAM as the hypervisor loads the kernel and
the guest first touches memory. How long that takes depends on how fragmented the host's
free memory is, so this result belongs to the host state the run records.
"""
import itertools
import json
import os
from pathlib import Path
import random
import re
import statistics
import subprocess
import sys
import threading
import time

from boot_target import BASELINE, WORK
from fast_zstd import digest, host_details
from initcall_trim import BLACKLIST, boot, check, require_no_new_kernel_records

OUT = Path("../out").resolve()
REPO = OUT.parent
ARCHIVE, IMAGE = OUT / "initramfs.cpio", OUT / "rootfs.ext4"
COMMON = ["ROOT_MODE=pmem", f"ROOTFS={IMAGE}", f"INITCALL_BLACKLIST={BLACKLIST}"]
REFERENCE = [*COMMON, "GUEST_THP=on"]
CANDIDATE = [*COMMON, "GUEST_THP=off"]
WORKLOADS = ("hello", "fileio", "timer", "exit3", "kill", "fstree", "entropy", "memtouch")
BENCH = [sys.executable, "../scripts/bench-boot.py"]
IMAGE_DIGEST = WORK / "rootfs.sha256"
THP = Path("/sys/kernel/mm/transparent_hugepage")


def require_unchanged_image():
    if digest(IMAGE) != IMAGE_DIGEST.read_text():
        sys.exit("guest writes reached the root image file")


def prepare():
    if digest(ARCHIVE) != BASELINE:
        sys.exit("raw archive differs from the pinned build; rebuild or review BASELINE")
    IMAGE_DIGEST.write_text(digest(IMAGE))
    print(f"{ARCHIVE.name}: sha256 {digest(ARCHIVE)} (pinned build)")
    print(f"{IMAGE.name}: sha256 {IMAGE_DIGEST.read_text()}")
    host_details()
    meminfo = dict(line.split(":") for line in Path("/proc/meminfo").read_text().splitlines())
    print(f"host THP enabled: {(THP / 'enabled').read_text().strip()}; "
          f"defrag: {(THP / 'defrag').read_text().strip()}")
    print("host memory: " + ", ".join(f"{k} {meminfo[k].strip()}" for k in
                                      ("MemTotal", "MemFree", "MemAvailable", "AnonHugePages")))
    print(f"host free memory already in 2 MiB or larger blocks: {free_huge_mib()} MiB")


def free_huge_mib():
    """Free memory the host can hand out as huge pages without compacting first."""
    total = 0
    for line in Path("/proc/buddyinfo").read_text().splitlines():
        counts = [int(n) for n in line.split()[4:]]
        total += sum(n << order for order, n in enumerate(counts) if order >= 9) * 4096
    return total >> 20


def kernel_load_ms(thp, log):
    """Boot the default guest once with the hypervisor's own log on. Return milliseconds
    from 'Loading kernel' to 'PVH kernel loaded', and from start to the guest's entry."""
    kernel = os.environ.get("KERNEL", "/var/lib/mjolnir/vmlinux-ch")
    hypervisor = os.environ.get("CLOUD_HYPERVISOR", "/usr/local/bin/cloud-hypervisor")
    vsock = WORK / "attr.vsock"
    vsock.unlink(missing_ok=True)
    subprocess.run([hypervisor, "-v", "--log-file", log, "--kernel", kernel,
                    "--pmem", f"file={IMAGE},discard_writes=on",
                    "--vsock", f"cid=3,socket={vsock}",
                    "--cmdline", "console=ttyS0 reboot=k panic=1 quiet root=/dev/pmem0 rw "
                    f"rootfstype=ext4 rootflags=dax init=/init initcall_blacklist={BLACKLIST}",
                    "--cpus", "boot=1", "--memory", f"size=512M,thp={thp}",
                    "--serial", f"file={WORK / 'attr-serial.log'}", "--console", "off"],
                   timeout=20, check=True)
    text = log.read_text(errors="replace")

    def at(pattern):
        return 1000 * float(re.search(rf"^cloud-hypervisor:\s+([\d.]+)s: .*{pattern}", text, re.M)[1])
    return at("PVH kernel loaded") - at("Loading kernel"), at("Kernel code 0x40")


def attribution():
    """Where the launch-to-kernel-entry phase goes, from the hypervisor's own log."""
    samples = {"on": [], "off": []}
    for i in range(5):
        for thp in ("on", "off") if i % 2 else ("off", "on"):
            samples[thp].append(kernel_load_ms(thp, WORK / f"attr-{thp}-{i}.log"))
    for thp, runs in samples.items():
        load = statistics.median(r[0] for r in runs)
        entry = statistics.median(r[1] for r in runs)
        print(f"thp={thp}: hypervisor loads the kernel in a median {load:.1f} ms of "
              f"{entry:.1f} ms before guest entry, over 5 boots (hypervisor logging on)")
    sys.stdout.flush()
    subprocess.run([*BENCH, "--profile", "--rounds", "5", "--variant", "thp-on", *REFERENCE,
                    "--variant", "thp-off", *CANDIDATE], check=True)


def differential():
    for workload in WORKLOADS:
        reference = boot(REFERENCE, workload, WORK / f"on-{workload}.log")
        candidate = boot(CANDIDATE, workload, WORK / f"off-{workload}.log")
        result = check(reference, candidate)
        if result.returncode:
            sys.exit(f"{workload}: {result.stdout}{result.stderr}")
        print(f"{workload}: {result.stdout.strip()}")
    require_no_new_kernel_records(sorted(WORK.glob("on-*.log")), sorted(WORK.glob("off-*.log")))
    require_unchanged_image()
    print("root image unchanged after every workload")


def mutation():
    log = (WORK / "off-memtouch.log").read_bytes()
    mutant = WORK / "mutant.log"
    mutant.write_bytes(re.sub(rb"sum=(\d)", lambda m: b"sum=%d" % ((int(m[1]) + 1) % 10), log, count=1))
    result = check(WORK / "on-memtouch.log", mutant)
    if mutant.read_bytes() == log or result.returncode != 1:
        sys.exit(f"expected a log mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a memtouch log with one changed digit")
    # A real boot whose --memory option is wrong in a way that matters: 96 MiB cannot hold
    # the 192 MiB the workload touches. The checker must reject it.
    broken = [*COMMON, "GUEST_THP=off", "MEMORY=96M"]
    serial = boot(broken, "memtouch", WORK / "mutant-boot.log", require_result=False)
    result = check(WORK / "on-memtouch.log", serial)
    if result.returncode != 1:
        sys.exit(f"expected a boot mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a real thp=off boot with too little guest memory for memtouch")


def timed_boot(settings, serial):
    """Milliseconds from launch to hypervisor exit for one memtouch boot. Waits without a
    timeout argument, because Python's timed wait polls and would round to 50 ms."""
    env = dict(os.environ, SERIAL=str(serial), APP="/app/workloads/memtouch.js",
               **dict(s.split("=", 1) for s in settings))
    start = time.monotonic()
    proc = subprocess.Popen(["sh", "../scripts/boot.sh"], env=env, stderr=subprocess.DEVNULL)
    watchdog = threading.Timer(20, proc.kill)
    watchdog.start()
    try:
        proc.wait()
        ms = 1000 * (time.monotonic() - start)
    finally:
        watchdog.cancel()
    if proc.returncode or b"bun-microkernel: exit 0" not in serial.read_bytes().splitlines():
        sys.exit(f"{serial.name}: memtouch boot failed or timed out")
    return ms


def memtouch_guard(gate, logs):
    """Paired launch-to-exit time of the memory-touching workload. Huge pages exist to make
    this kind of program faster, so it is where turning them off should cost."""
    limit = gate["max_memtouch_exit_regression_percent"]
    slots = (("ref-a", "thp-on", REFERENCE), ("ref-b", "thp-on", REFERENCE),
             ("cand", "thp-off", CANDIDATE))
    orders = list(itertools.permutations(slots)) * (gate["rounds"] // 6)
    random.Random(1).shuffle(orders)
    for _, _, settings in slots[1:]:
        boot(settings, "memtouch", WORK / "memtouch-warm.log")
    samples = {slot: [] for slot, _, _ in slots}
    for i, order in enumerate(orders):
        for slot, name, settings in order:
            ms = timed_boot(settings, logs / f"memtouch-{i + 1:02d}-{slot}.log")
            samples[slot].append(ms)
            print(f"memtouch {i + 1} {slot} {name}: exit {ms:.1f} ms", flush=True)

    def change(slot):
        return statistics.median(100 * (b - a) / a for a, b in zip(samples["ref-a"], samples[slot]))
    noise = 2 * statistics.median(abs(100 * (b - a) / a)
                                  for a, b in zip(samples["ref-a"], samples["ref-b"]))
    ref, cand = statistics.median(samples["ref-a"]), statistics.median(samples["cand"])
    print(f"Guard memtouch exit: reference {ref:.1f} ms, candidate {cand:.1f} ms, median paired "
          f"change {change('cand'):+.1f}% (limit +{limit}%); reference against itself "
          f"{change('ref-b'):+.1f}%, noise floor {noise:.1f}%")
    return change("cand") <= limit


def benchmark():
    gate = json.loads(os.environ["VERIFY_GATE"])
    logs = WORK / "bench-logs"
    print(f"host free memory in 2 MiB or larger blocks before the benchmark: {free_huge_mib()} MiB",
          flush=True)
    code = subprocess.call([*BENCH, "--paired-gate", "--gate", json.dumps(gate),
                            "--logs", logs, "--variant", "thp-on", *REFERENCE,
                            "--variant", "thp-off", *CANDIDATE])
    sys.stdout.flush()
    kept = sorted(logs.glob("[0-9]*.log"))
    result = check(WORK / "on-hello.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"benchmark boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every measured boot checked against the reference: {result.stdout.strip()}")
    within = memtouch_guard(gate, logs)
    kept = sorted(logs.glob("memtouch-*.log"))
    result = check(WORK / "on-memtouch.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"memtouch boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every memtouch boot checked against the reference: {result.stdout.strip()}")
    require_no_new_kernel_records([*logs.glob("*-ref-*.log"), *WORK.glob("on-*.log")],
                                  sorted(logs.glob("*-cand.log")))
    require_unchanged_image()
    if not within:
        sys.exit("Gate rejected candidate: memtouch exit regression above the limit")
    sys.exit(code)


def promote():
    defaults = Path("../scripts/defaults.sh")
    text = defaults.read_text()
    current = re.search(r"^GUEST_THP_DEFAULT=(.*)$", text, re.M)
    if current is None:
        sys.exit("unexpected scripts/defaults.sh")
    defaults.write_text(text.replace(current[0], "GUEST_THP_DEFAULT=off"))
    print("scripts/defaults.sh now sets GUEST_THP_DEFAULT=off")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    stages = {f.__name__: f for f in
              (prepare, attribution, differential, mutation, benchmark, promote)}
    if stage not in stages:
        sys.exit(f"unknown stage {stage}")
    stages[stage]()
