"""Skip kernel initcalls for hardware and features the guest never uses, on the pmem root."""
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

from boot_target import BASELINE, WORK
from fast_zstd import digest, host_details

OUT = Path("../out").resolve()
ARCHIVE = OUT / "initramfs.cpio"
IMAGE = OUT / "rootfs.ext4"
# Each entry: the initcall, and what the guest loses without it.
SKIPPED = {
    "jent_mod_init": "jitter-entropy RNG for the kernel crypto API",
    "loop_init": "/dev/loop* block devices",
    "nvme_core_init": "NVMe support (the VM has no NVMe device)",
    "virtio_rng_driver_init": "/dev/hwrng from the hypervisor's virtio-rng device",
    "init_acpi_pm_clocksource": "the ACPI PM timer as a backup clocksource",
    "param_sysfs_builtin_init": "/sys/module/*/parameters for built-in drivers",
    "svm_init": "KVM on AMD inside the guest (/dev/kvm)",
    "vmx_init": "KVM on Intel inside the guest",
    "brd_init": "/dev/ram* RAM disks",
}
BLACKLIST = ",".join(SKIPPED)
COMMON = ["ROOT_MODE=pmem", f"ROOTFS={IMAGE}"]
REFERENCE = [*COMMON, "INITCALL_BLACKLIST="]
CANDIDATE = [*COMMON, f"INITCALL_BLACKLIST={BLACKLIST}"]
WORKLOADS = ("hello", "fileio", "timer", "exit3", "kill", "fstree", "entropy")
CHECKER = ["lean", "+leanprover/lean4:v4.35.0", "-DwarningAsError=true", "--run", "Console.lean"]
BENCH = [sys.executable, "../scripts/bench-boot.py"]
IMAGE_DIGEST = WORK / "rootfs.sha256"
PROBE = WORK / "probe.cpio"
KERNEL_RECORD = re.compile(rb"^\[\s*\d+\.\d+\] (.*?)\r?$", re.M)


def boot(settings, workload, serial, require_result=True):
    env = dict(os.environ, SERIAL=str(serial), **dict(s.split("=", 1) for s in settings))
    if workload != "hello":
        env["APP"] = f"/app/workloads/{workload}.js"
    subprocess.run(["sh", "../scripts/boot.sh"], env=env, timeout=20, stderr=subprocess.DEVNULL)
    lines = serial.read_bytes().splitlines()
    if require_result and not any(
            line.startswith((b"bun-microkernel: exit ", b"bun-microkernel: signal "))
            for line in lines):
        sys.exit(f"{serial.name}: pid 1 reported no result")
    return serial


def check(reference, *candidates):
    return subprocess.run([*CHECKER, reference, *candidates], capture_output=True, text=True)


def kernel_records(path):
    """Kernel console records with timestamps removed and numbers masked."""
    return {re.sub(rb"-?\d+", b"#", m[1]) for m in KERNEL_RECORD.finditer(path.read_bytes())}


def require_no_new_kernel_records(references, candidates):
    allowed = set().union(*(kernel_records(p) for p in references))
    new = set().union(*(kernel_records(p) for p in candidates)) - allowed
    if new:
        sys.exit(f"candidate printed kernel records the reference never did: {sorted(new)}")
    print(f"no new kernel records in {len(candidates)} candidate logs "
          f"(reference records: {len(allowed)})")


def require_unchanged_image():
    if digest(IMAGE) != IMAGE_DIGEST.read_text():
        sys.exit("guest writes reached the root image file")


def prepare():
    if digest(ARCHIVE) != BASELINE:
        sys.exit("raw archive differs from the pinned build; rebuild or review BASELINE")
    IMAGE_DIGEST.write_text(digest(IMAGE))
    print(f"{ARCHIVE.name}: sha256 {digest(ARCHIVE)} (pinned build)")
    print(f"{IMAGE.name}: sha256 {IMAGE_DIGEST.read_text()}")
    for name, loss in SKIPPED.items():
        print(f"skip {name}: {loss}")
    host_details()
    probe = WORK / "probe"
    probe.mkdir()
    subprocess.run(["musl-gcc", "-static", "-Os", "-o", probe / "init", "initcall_probe.c"],
                   check=True)
    with PROBE.open("wb") as out:
        subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], cwd=probe, input=b"init\n",
                       stdout=out, check=True)


def attribution():
    """Median per-initcall cost over five probe boots, then the reference's phase profile."""
    kernel = os.environ.get("KERNEL", "/var/lib/mjolnir/vmlinux-ch")
    hypervisor = os.environ.get("CLOUD_HYPERVISOR", "/usr/local/bin/cloud-hypervisor")
    runs = []
    for i in range(5):
        log = WORK / f"probe-{i}.log"
        subprocess.run([hypervisor, "--kernel", kernel, "--initramfs", PROBE,
                        "--pmem", f"file={IMAGE},discard_writes=on",
                        "--cmdline", "console=ttyS0 reboot=k panic=1 quiet initcall_debug rdinit=/init",
                        "--cpus", "boot=1", "--memory", "size=512M",
                        "--serial", f"file={log}", "--console", "off"],
                       timeout=20, stderr=subprocess.DEVNULL, check=True)
        text = log.read_text(errors="replace")
        runs.append({m[1].split("+")[0]: int(m[2]) for m in
                     re.finditer(r"initcall (\S+) returned \S+ after (\d+) usecs", text)})
    names = set().union(*runs)
    median = {n: statistics.median(r.get(n, 0) for r in runs) / 1000 for n in names}
    total = sum(median.values())
    print(f"initcalls: median total {total:.1f} ms over 5 probe boots (initcall_debug adds overhead)")
    for name, ms in sorted(median.items(), key=lambda kv: -kv[1])[:15]:
        mark = "skip" if name in SKIPPED else "keep"
        print(f"  {ms:6.2f} ms  {mark}  {name}")
    skipped = sum(median.get(n, 0) for n in SKIPPED)
    print(f"skipped initcalls: {skipped:.1f} ms of {total:.1f} ms")
    sys.stdout.flush()
    subprocess.run([*BENCH, "--profile", "--rounds", "5", "--variant", "pmem-full", *REFERENCE],
                   check=True)


def differential():
    for workload in WORKLOADS:
        reference = boot(REFERENCE, workload, WORK / f"full-{workload}.log")
        candidate = boot(CANDIDATE, workload, WORK / f"trim-{workload}.log")
        result = check(reference, candidate)
        if result.returncode:
            sys.exit(f"{workload}: {result.stdout}{result.stderr}")
        print(f"{workload}: {result.stdout.strip()}")
    require_no_new_kernel_records(sorted(WORK.glob("full-*.log")), sorted(WORK.glob("trim-*.log")))
    require_unchanged_image()
    print("root image unchanged after every workload")


def mutation():
    log = (WORK / "trim-entropy.log").read_bytes()
    mutant = WORK / "mutant.log"
    mutant.write_bytes(log.replace(b"distinct=true", b"distinct=false", 1))
    result = check(WORK / "full-entropy.log", mutant)
    if mutant.read_bytes() == log or result.returncode != 1:
        sys.exit(f"expected a log mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a log reporting repeated random bytes")
    # A real boot that also skips an initcall the guest needs (character devices, including
    # the console) must be rejected.
    broken = [*COMMON, f"INITCALL_BLACKLIST={BLACKLIST},chr_dev_init"]
    serial = boot(broken, "hello", WORK / "mutant-boot.log", require_result=False)
    result = check(WORK / "full-hello.log", serial)
    if result.returncode != 1:
        sys.exit(f"expected a boot mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a real boot that also skipped chr_dev_init")


def benchmark():
    logs = WORK / "bench-logs"
    code = subprocess.call([*BENCH, "--paired-gate", "--gate", os.environ["VERIFY_GATE"],
                            "--logs", logs, "--variant", "pmem-full", *REFERENCE,
                            "--variant", "pmem-trimmed", *CANDIDATE])
    sys.stdout.flush()
    kept = sorted(logs.glob("*.log"))
    result = check(WORK / "full-hello.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"benchmark boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every measured boot checked against the reference: {result.stdout.strip()}")
    require_no_new_kernel_records([*logs.glob("*-ref-*.log"), *WORK.glob("full-*.log")],
                                  sorted(logs.glob("*-cand.log")))
    require_unchanged_image()
    sys.exit(code)


def promote():
    defaults = Path("../scripts/defaults.sh")
    text = defaults.read_text()
    current = re.search(r"^INITCALL_BLACKLIST_DEFAULT=(.*)$", text, re.M)
    if current is None:
        sys.exit("unexpected scripts/defaults.sh")
    defaults.write_text(text.replace(current[0], f"INITCALL_BLACKLIST_DEFAULT={BLACKLIST}"))
    print(f"scripts/defaults.sh now sets INITCALL_BLACKLIST_DEFAULT={BLACKLIST}")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    stages = {f.__name__: f for f in
              (prepare, attribution, differential, mutation, benchmark, promote)}
    if stage not in stages:
        sys.exit(f"unknown stage {stage}")
    stages[stage]()
