"""Compare a DAX pmem ext4 root with the pinned initramfs across the workload corpus."""
import os
import re
from pathlib import Path
import subprocess
import sys

from boot_target import BASELINE, WORK
from fast_zstd import digest, host_details

OUT = Path("../out").resolve()
ARCHIVE = OUT / "initramfs.cpio"
IMAGE = OUT / "rootfs.ext4"
REFERENCE = ["ROOT_MODE=initramfs", f"INITRAMFS={ARCHIVE}"]
CANDIDATE = ["ROOT_MODE=pmem", f"ROOTFS={IMAGE}"]
WORKLOADS = ("hello", "fileio", "timer", "exit3", "kill", "fstree", "entropy")
CHECKER = ["lean", "+leanprover/lean4:v4.35.0", "-DwarningAsError=true", "--run", "Console.lean"]
BENCH = [sys.executable, "../scripts/bench-boot.py"]
IMAGE_DIGEST = WORK / "rootfs.sha256"


def boot(settings, workload, serial):
    env = dict(os.environ, SERIAL=str(serial), **dict(s.split("=", 1) for s in settings))
    if workload != "hello":
        env["APP"] = f"/app/workloads/{workload}.js"
    subprocess.run(["sh", "../scripts/boot.sh"], env=env, timeout=20, stderr=subprocess.DEVNULL)
    lines = serial.read_bytes().splitlines()
    if not any(line.startswith((b"bun-microkernel: exit ", b"bun-microkernel: signal "))
               for line in lines):
        sys.exit(f"{serial.name}: pid 1 reported no result")
    return serial


def check(reference, *candidates):
    return subprocess.run([*CHECKER, reference, *candidates], capture_output=True, text=True)


def require_unchanged_image():
    if digest(IMAGE) != IMAGE_DIGEST.read_text():
        sys.exit("guest writes reached the root image file")


def prepare():
    if digest(ARCHIVE) != BASELINE:
        sys.exit("raw archive differs from the pinned reference; rebuild or review BASELINE")
    IMAGE_DIGEST.write_text(digest(IMAGE))
    for path in (ARCHIVE, IMAGE):
        print(f"{path.name}: {path.stat().st_size} bytes, {path.stat().st_blocks * 512} allocated; "
              f"sha256 {digest(path)}")
    host_details()
    subprocess.run(["mke2fs", "-V"], check=True)


def differential():
    for workload in WORKLOADS:
        reference = boot(REFERENCE, workload, WORK / f"initramfs-{workload}.log")
        candidate = boot(CANDIDATE, workload, WORK / f"pmem-{workload}.log")
        result = check(reference, candidate)
        if result.returncode:
            sys.exit(f"{workload}: {result.stdout}{result.stderr}")
        print(f"{workload}: {result.stdout.strip()}")
    require_unchanged_image()
    print("root image unchanged after every workload, including fileio's writes to /")


def mutation():
    # 1. A corrupted log must be caught.
    log = (WORK / "pmem-hello.log").read_bytes()
    mutant = WORK / "mutant.log"
    mutant.write_bytes(log.replace(b"hello sum", b"hellp sum", 1))
    result = check(WORK / "initramfs-hello.log", mutant)
    if mutant.read_bytes() == log or result.returncode != 1:
        sys.exit(f"expected a log mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected one changed program byte in a log")
    # 2. A root image with one changed byte in one file must be caught by a real boot.
    image, passwd = WORK / "mutant.ext4", WORK / "passwd"
    subprocess.run(["cp", "--sparse=always", IMAGE, image], check=True)
    passwd.write_text("root:x:0:0:root:/root:/bin/falsf\n")
    subprocess.run(["debugfs", "-w", "-R", "rm /etc/passwd", image], capture_output=True)
    edit = subprocess.run(["debugfs", "-w", "-R", f"write {passwd} /etc/passwd", image],
                          capture_output=True, text=True)
    serial = boot(["ROOT_MODE=pmem", f"ROOTFS={image}"], "fstree", WORK / "mutant-fstree.log")
    result = check(WORK / "initramfs-fstree.log", serial)
    if not re.search(rb"^fstree: \d+ entries", serial.read_bytes(), re.M) or result.returncode != 1:
        sys.exit(f"expected an image mismatch, got {result.returncode}: {result.stdout}"
                 f"{result.stderr}{edit.stderr}")
    print("checker rejected a root image with one changed byte in /etc/passwd")


def benchmark():
    logs = WORK / "bench-logs"
    code = subprocess.call([*BENCH, "--paired-gate", "--gate", os.environ["VERIFY_GATE"],
                            "--logs", logs, "--variant", "initramfs", *REFERENCE,
                            "--variant", "pmem", *CANDIDATE])
    sys.stdout.flush()
    kept = sorted(logs.glob("*.log"))
    result = check(WORK / "initramfs-hello.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"benchmark boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every measured boot checked against the reference: {result.stdout.strip()}")
    require_unchanged_image()
    sys.exit(code)


def promote():
    defaults = Path("../scripts/defaults.sh")
    text = defaults.read_text()
    if "ROOT_MODE_DEFAULT=initramfs" not in text and "ROOT_MODE_DEFAULT=pmem" not in text:
        sys.exit("unexpected scripts/defaults.sh")
    defaults.write_text(text.replace("ROOT_MODE_DEFAULT=initramfs", "ROOT_MODE_DEFAULT=pmem"))
    print("scripts/defaults.sh now sets ROOT_MODE_DEFAULT=pmem")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    if stage == "attribution":
        sys.exit(subprocess.call([*BENCH, "--profile", "--rounds", "5",
                                  "--variant", "initramfs", *REFERENCE,
                                  "--variant", "pmem", *CANDIDATE]))
    stages = {f.__name__: f for f in (prepare, differential, mutation, benchmark, promote)}
    if stage not in stages:
        sys.exit(f"unknown stage {stage}")
    stages[stage]()
