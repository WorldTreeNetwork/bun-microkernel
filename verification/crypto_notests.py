"""Skip the kernel's boot-time crypto self-tests (cryptomgr.notests) on the default guest.

Only one kernel command-line word differs. The kernel still registers every algorithm;
it marks each one tested without running its known-answer vectors. Bun's own crypto is
userspace code and is not affected.
"""
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

from boot_target import BASELINE, WORK
from fast_zstd import digest, host_details
from initcall_trim import BLACKLIST, boot, check, require_no_new_kernel_records

OUT = Path("../out").resolve()
ARCHIVE, IMAGE = OUT / "initramfs.cpio", OUT / "rootfs.ext4"
FLAG = "cryptomgr.notests"
COMMON = ["ROOT_MODE=pmem", f"ROOTFS={IMAGE}", f"INITCALL_BLACKLIST={BLACKLIST}"]
REFERENCE = [*COMMON, "CMDLINE_EXTRA="]
CANDIDATE = [*COMMON, f"CMDLINE_EXTRA={FLAG}"]
WORKLOADS = ("hello", "fileio", "timer", "exit3", "kill", "fstree", "entropy", "memtouch")
BENCH = [sys.executable, "../scripts/bench-boot.py"]
IMAGE_DIGEST = WORK / "rootfs.sha256"
PROBE = WORK / "probe.cpio"
# The initcalls that run or wait for self-tests on this kernel.
CRYPTO_INITCALLS = ("crypto_algapi_init", "aesni_init")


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
    probe = WORK / "probe"
    probe.mkdir()
    subprocess.run(["musl-gcc", "-static", "-Os", "-o", probe / "init", "initcall_probe.c"],
                   check=True)
    with PROBE.open("wb") as out:
        subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], cwd=probe, input=b"init\n",
                       stdout=out, check=True)


def probe_boot(extra, log):
    """Boot the probe with initcall_debug. Return each initcall's microseconds and the
    kernel's own timestamp, in milliseconds, for starting init."""
    kernel = os.environ.get("KERNEL", "/var/lib/mjolnir/vmlinux-ch")
    hypervisor = os.environ.get("CLOUD_HYPERVISOR", "/usr/local/bin/cloud-hypervisor")
    vsock = WORK / "probe.vsock"
    vsock.unlink(missing_ok=True)
    subprocess.run([hypervisor, "--kernel", kernel, "--initramfs", PROBE,
                    "--pmem", f"file={IMAGE},discard_writes=on",
                    "--vsock", f"cid=3,socket={vsock}",
                    "--cmdline", "console=ttyS0 reboot=k panic=1 quiet initcall_debug "
                    f"rdinit=/init initcall_blacklist={BLACKLIST} {extra}".strip(),
                    "--cpus", "boot=1", "--memory", "size=512M",
                    "--serial", f"file={log}", "--console", "off"],
                   timeout=20, stderr=subprocess.DEVNULL, check=True)
    text = log.read_text(errors="replace")
    calls = {m[1].split("+")[0]: int(m[2]) for m in
             re.finditer(r"initcall (\S+) returned \S+ after (\d+) usecs", text)}
    return calls, 1000 * float(re.search(r"\[\s*(\d+\.\d+)\] Run /init", text)[1])


def attribution():
    """The self-tests' cost measured inside the guest, where host scheduling matters less."""
    runs = {"": [], FLAG: []}
    for i in range(7):
        for extra in ("", FLAG) if i % 2 else (FLAG, ""):
            runs[extra].append(probe_boot(extra, WORK / f"probe-{bool(extra)}-{i}.log"))
    for extra, boots in runs.items():
        name = extra or "self-tests on"
        parts = ", ".join(f"{c} {statistics.median(b[0].get(c, 0) for b in boots) / 1000:.2f} ms"
                          for c in CRYPTO_INITCALLS)
        total = statistics.median(sum(b[0].values()) for b in boots) / 1000
        print(f"{name}: {parts}; all initcalls {total:.1f} ms; kernel starts init at "
              f"{statistics.median(b[1] for b in boots):.1f} ms (medians of 7 probe boots, "
              "initcall_debug on)")
    sys.stdout.flush()
    subprocess.run([*BENCH, "--profile", "--rounds", "5", "--variant", "self-tests", *REFERENCE,
                    "--variant", "notests", *CANDIDATE], check=True)


def differential():
    for workload in WORKLOADS:
        reference = boot(REFERENCE, workload, WORK / f"ref-{workload}.log")
        candidate = boot(CANDIDATE, workload, WORK / f"cand-{workload}.log")
        result = check(reference, candidate)
        if result.returncode:
            sys.exit(f"{workload}: {result.stdout}{result.stderr}")
        print(f"{workload}: {result.stdout.strip()}")
    require_no_new_kernel_records(sorted(WORK.glob("ref-*.log")), sorted(WORK.glob("cand-*.log")))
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
    # A real boot of this change made wrongly: the word glued to the one before it, as a
    # missing space in the launcher would do. The kernel cannot find init and panics.
    serial = WORK / "mutant-boot.log"
    glued = ("console=ttyS0 reboot=k panic=1 quiet root=/dev/pmem0 rw rootfstype=ext4 "
             f"rootflags=dax init=/init{FLAG}")
    env = dict(os.environ, SERIAL=str(serial), CMDLINE=glued, CMDLINE_EXTRA="", FEATURE_OVERRIDE="1",
               **dict(s.split("=", 1) for s in COMMON))
    proc = subprocess.Popen(["sh", "../scripts/boot.sh"], env=env, stderr=subprocess.DEVNULL)
    try:
        proc.wait(timeout=5)  # panic=1 reboots the guest forever
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    result = check(WORK / "ref-hello.log", serial)
    if result.returncode != 1:
        sys.exit(f"expected a boot mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a real boot whose command line glued the new word to init=")


def benchmark():
    logs = WORK / "bench-logs"
    code = subprocess.call([*BENCH, "--paired-gate", "--gate", os.environ["VERIFY_GATE"],
                            "--logs", logs, "--variant", "self-tests", *REFERENCE,
                            "--variant", "notests", *CANDIDATE])
    sys.stdout.flush()
    kept = sorted(logs.glob("*.log"))
    result = check(WORK / "ref-hello.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"benchmark boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every measured boot checked against the reference: {result.stdout.strip()}")
    require_no_new_kernel_records([*logs.glob("*-ref-*.log"), *WORK.glob("ref-*.log")],
                                  sorted(logs.glob("*-cand.log")))
    require_unchanged_image()
    sys.exit(code)


def promote():
    defaults = Path("../scripts/defaults.sh")
    text = defaults.read_text()
    current = re.search(r"^CMDLINE_EXTRA_DEFAULT=(.*)$", text, re.M)
    if current is None:
        sys.exit("unexpected scripts/defaults.sh")
    defaults.write_text(text.replace(current[0], f"CMDLINE_EXTRA_DEFAULT={FLAG}"))
    print(f"scripts/defaults.sh now sets CMDLINE_EXTRA_DEFAULT={FLAG}")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    stages = {f.__name__: f for f in
              (prepare, attribution, differential, mutation, benchmark, promote)}
    if stage not in stages:
        sys.exit(f"unknown stage {stage}")
    stages[stage]()
