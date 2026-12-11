"""Replace Mjolnir's general-purpose guest kernel with one built only for this guest.

Same kernel source branch, same image, same command line. The candidate is the ELF that
scripts/build-kernel.sh makes from kernel/bun-guest.config: an allow-list of options,
everything else off. The reference is the kernel Mjolnir installs on the host.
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

from boot_target import BASELINE, WORK
from fast_zstd import digest, host_details
from guest_agent import agent_failures, agent_session
from guest_thp import timed_boot
from initcall_trim import BLACKLIST, boot, check, require_no_new_kernel_records

OUT = Path("../out").resolve()
ARCHIVE, IMAGE = OUT / "initramfs.cpio", OUT / "rootfs.ext4"
FRAGMENT = Path("../kernel/bun-guest.config").resolve()
REFERENCE_KERNEL = Path("/var/lib/mjolnir/vmlinux-ch")
# The reference this target was written against. Mjolnir replaces the file when it
# rebuilds its kernel; re-pin by hand and say so when that happens.
REFERENCE_PIN = "744fe3745f5b"
CANDIDATE_KERNEL = OUT / "kernel/vmlinux-min"
COMMON = ["ROOT_MODE=pmem", f"ROOTFS={IMAGE}", f"INITCALL_BLACKLIST={BLACKLIST}",
          "CMDLINE_EXTRA=", "GUEST_THP=on", "AGENT_VSOCK=out/agent.vsock"]
REFERENCE = [*COMMON, f"KERNEL={REFERENCE_KERNEL}"]
# The candidate skips only the initcall its kernel contains, as the launcher does by
# default. The other eight names in BLACKLIST are functions it was built without.
CANDIDATE = [*COMMON[:2], "INITCALL_BLACKLIST=param_sysfs_builtin_init", *COMMON[3:],
             f"KERNEL={CANDIDATE_KERNEL}"]
WORKLOADS = ("hello", "fileio", "timer", "exit3", "kill", "fstree", "entropy", "memtouch")
BENCH = [sys.executable, "../scripts/bench-boot.py"]
IMAGE_DIGEST = WORK / "rootfs.sha256"
VERBOSE = ("console=ttyS0 reboot=k panic=1 root=/dev/pmem0 rw rootfstype=ext4 "
           "rootflags=dax init=/init")


def require_unchanged_image():
    if digest(IMAGE) != IMAGE_DIGEST.read_text():
        sys.exit("guest writes reached the root image file")


def load_span(kernel):
    """Bytes of guest memory the ELF's load segments cover, first address to last."""
    rows = re.findall(r"LOAD\s+\S+\s+\S+\s+(0x[0-9a-f]+)\s+\S+\s+(0x[0-9a-f]+)",
                      subprocess.run(["readelf", "-lW", kernel], capture_output=True, text=True,
                                     check=True).stdout)
    spans = [(int(a, 16), int(a, 16) + int(m, 16)) for a, m in rows]
    return max(e for _, e in spans) - min(s for s, _ in spans)


def prepare():
    if digest(ARCHIVE) != BASELINE:
        sys.exit("raw archive differs from the pinned build; rebuild or review BASELINE")
    if not digest(REFERENCE_KERNEL).startswith(REFERENCE_PIN):
        sys.exit("Mjolnir's kernel differs from the pinned reference; review REFERENCE_PIN")
    built = set(Path(f"{CANDIDATE_KERNEL}.config").read_text().splitlines())
    missing = [l for l in FRAGMENT.read_text().splitlines()
               if l.startswith("CONFIG_") and l not in built]
    if missing:
        sys.exit(f"candidate kernel was not built from the current fragment: {missing}")
    IMAGE_DIGEST.write_text(digest(IMAGE))
    print(f"{ARCHIVE.name}: sha256 {digest(ARCHIVE)} (pinned build)")
    print(f"{IMAGE.name}: sha256 {IMAGE_DIGEST.read_text()}")
    print(f"reference kernel {REFERENCE_KERNEL}: sha256 {digest(REFERENCE_KERNEL)} (pinned)")
    print(f"candidate kernel {CANDIDATE_KERNEL.name}: sha256 {digest(CANDIDATE_KERNEL)}")
    print(f"{FRAGMENT.name}: sha256 {digest(FRAGMENT)}, "
          f"{sum(l.startswith('CONFIG_') for l in FRAGMENT.read_text().splitlines())} options")
    source = subprocess.run(["git", "-C", OUT / "kernel/linux", "rev-parse", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    print(f"kernel source: cloud-hypervisor/linux {source}")
    subprocess.run(["gcc", "--version"], stdout=subprocess.DEVNULL, check=True)
    print(subprocess.run(["gcc", "--version"], capture_output=True, text=True).stdout.splitlines()[0])
    host_details()


def verbose_boot(kernel, log):
    """One boot with the kernel's full log. Returns the kernel's own milliseconds at the
    moment it starts init, and the memory it reports as available in KiB."""
    env = dict(os.environ, SERIAL=str(log), CMDLINE=VERBOSE, KERNEL=str(kernel),
               **dict(s.split("=", 1) for s in COMMON))
    subprocess.run(["sh", "../scripts/boot.sh"], env=env, timeout=20, stderr=subprocess.DEVNULL,
                   check=True)
    text = log.read_text(errors="replace")
    return (1000 * float(re.search(r"\[\s*(\d+\.\d+)\] Run /init", text)[1]),
            int(re.search(r"Memory: (\d+)K/", text)[1]))


def attribution():
    """Size on disk and in guest memory, memory left for the program, then the time budget."""
    for name, kernel in (("mjolnir", REFERENCE_KERNEL), ("minimal", CANDIDATE_KERNEL)):
        boots = [verbose_boot(kernel, WORK / f"verbose-{name}-{i}.log") for i in range(5)]
        print(f"{name}: file {kernel.stat().st_size / 2**20:.1f} MiB, loaded span "
              f"{load_span(kernel) / 2**20:.1f} MiB, guest memory available at boot "
              f"{statistics.median(b[1] for b in boots) / 1024:.1f} MiB of 512; with the full "
              f"kernel log on the serial port the kernel starts init at "
              f"{statistics.median(b[0] for b in boots):.0f} ms by its own clock "
              "(median of 5 boots)")
    sys.stdout.flush()
    subprocess.run([*BENCH, "--profile", "--rounds", "5", "--variant", "mjolnir", *REFERENCE,
                    "--variant", "minimal", *CANDIDATE], check=True)


def differential():
    for workload in WORKLOADS:
        reference = boot(REFERENCE, workload, WORK / f"ref-{workload}.log")
        candidate = boot(CANDIDATE, workload, WORK / f"cand-{workload}.log")
        result = check(reference, candidate)
        if result.returncode:
            sys.exit(f"{workload}: {result.stdout}{result.stderr}")
        print(f"{workload}: {result.stdout.strip()}")
    require_no_new_kernel_records(sorted(WORK.glob("ref-*.log")), sorted(WORK.glob("cand-*.log")))

    # Mjolnir's boot agent over vsock: the same requests must get the same kind of answer.
    for name, settings in (("reference", REFERENCE), ("candidate", CANDIDATE)):
        replies, error, console = agent_session(settings, WORK / f"agent-{name}.log")
        problems = agent_failures(replies)
        if error or problems:
            sys.exit(f"{name} kernel: boot agent session failed: {error} {problems}")
        if b"bun-microkernel: exit 0" not in console.splitlines():
            sys.exit(f"{name} kernel: linger workload did not exit 0")
    result = check(WORK / "agent-reference.log", WORK / "agent-candidate.log")
    if result.returncode:
        sys.exit(f"agent session consoles differ: {result.stdout}{result.stderr}")
    print("boot agent answered ping, reseed_entropy and set_wall_time on both kernels; "
          f"consoles: {result.stdout.strip()}")

    # The environment handoff over vsock and, when sudo allows a TAP device, ip= with DNS.
    net = ["--net"] if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0 else []
    for name, kernel in (("reference", REFERENCE_KERNEL), ("candidate", CANDIDATE_KERNEL)):
        run = subprocess.run([sys.executable, "../scripts/check-env.py", *net],
                             env=dict(os.environ, KERNEL=str(kernel)), capture_output=True, text=True)
        lines = run.stdout.splitlines()
        (WORK / f"env-{name}.txt").write_text(re.sub(r"\(\d+\.\d+s\)", "(#s)", run.stdout))
        if run.returncode or not lines or lines[-1] != "0 failed":
            sys.exit(f"{name} kernel: environment checks failed:\n{run.stdout}{run.stderr}")
    if (WORK / "env-reference.txt").read_text() != (WORK / "env-candidate.txt").read_text():
        sys.exit("environment check results differ between the kernels")
    count = len((WORK / "env-candidate.txt").read_text().splitlines()) - 1
    print(f"{count} environment handoff checks passed identically on both kernels"
          + (", including ip= network configuration with DNS on a virtio-net device" if net
             else "; network check skipped (no passwordless sudo for a TAP device)"))
    require_unchanged_image()
    print("root image unchanged after every workload")


def mutation():
    log = (WORK / "cand-entropy.log").read_bytes()
    mutant = WORK / "mutant.log"
    mutant.write_bytes(re.sub(rb"sha256=([0-9a-f])",
                              lambda m: b"sha256=" + (b"0" if m[1] != b"0" else b"1"), log, count=1))
    result = check(WORK / "ref-entropy.log", mutant)
    if mutant.read_bytes() == log or result.returncode != 1:
        sys.exit(f"expected a log mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a log with one changed SHA-256 digit")
    # A real boot with a fault this work actually hit: a kernel that finds the UART by
    # the legacy probe instead of its ACPI description gets no transmit interrupts, so the
    # guest runs and powers off but the program's lines never reach the console.
    # pnpacpi=off puts the candidate kernel in that state.
    serial = WORK / "mutant-boot.log"
    # The feature table refuses the word, so the boot has to override it.
    boot([*CANDIDATE[:3], "CMDLINE_EXTRA=pnpacpi=off", "FEATURE_OVERRIDE=1", *CANDIDATE[4:]],
         "hello", serial, require_result=False)
    result = check(WORK / "ref-hello.log", serial)
    if result.returncode != 1:
        sys.exit(f"expected a boot mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a real boot of the candidate kernel without the ACPI-described "
          "UART, which loses the program's console lines")


def memtouch_guard(gate, logs):
    """Paired launch-to-exit time of the workload that touches 192 MiB a page at a time:
    the kernel's own page-fault and memory-management speed, which a smaller build with
    different options could make slower."""
    limit = gate["max_memtouch_exit_regression_percent"]
    slots = (("ref-a", "mjolnir", REFERENCE), ("ref-b", "mjolnir", REFERENCE),
             ("cand", "minimal", CANDIDATE))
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
    code = subprocess.call([*BENCH, "--paired-gate", "--gate", os.environ["VERIFY_GATE"],
                            "--logs", logs, "--variant", "mjolnir", *REFERENCE,
                            "--variant", "minimal", *CANDIDATE])
    sys.stdout.flush()
    kept = sorted(logs.glob("*.log"))
    result = check(WORK / "ref-hello.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"benchmark boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every measured boot checked against the reference: {result.stdout.strip()}")
    require_no_new_kernel_records([*logs.glob("*-ref-*.log"), *WORK.glob("ref-*.log")],
                                  sorted(logs.glob("*-cand.log")))
    guard = memtouch_guard(gate, logs)
    touched = sorted(logs.glob("memtouch-*.log"))
    result = check(WORK / "ref-memtouch.log", *touched)
    if result.returncode:
        sys.exit(f"memtouch boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every memtouch boot checked against the reference: {result.stdout.strip()}")
    require_unchanged_image()
    if not guard:
        print("Decision: reject (memtouch guard)")
        sys.exit(1)
    sys.exit(code)


def promote():
    defaults = Path("../scripts/defaults.sh")
    text = defaults.read_text()
    current = re.search(r"^KERNEL_DEFAULT=(.*)$", text, re.M)
    if current is None:
        sys.exit("unexpected scripts/defaults.sh")
    defaults.write_text(text.replace(current[0], "KERNEL_DEFAULT=out/kernel/vmlinux-min"))
    print("scripts/defaults.sh now sets KERNEL_DEFAULT=out/kernel/vmlinux-min")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    stages = {f.__name__: f for f in
              (prepare, attribution, differential, mutation, benchmark, promote)}
    if stage not in stages:
        sys.exit(f"unknown stage {stage}")
    stages[stage]()
