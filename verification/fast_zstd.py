"""Compare a fast Zstandard encoding with the pinned raw boot image."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from boot_target import BASELINE, CHECKER, RAW, WORK, mutation

CANDIDATE = WORK / "fast5.cpio.zst"
DECODED = WORK / "decoded.cpio"


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def host_details():
    kernel = Path(os.environ.get("KERNEL", "/var/lib/mjolnir/vmlinux-ch"))
    hypervisor = os.environ.get("CLOUD_HYPERVISOR", "/usr/local/bin/cloud-hypervisor")
    print(f"host {platform.release()} {platform.machine()}, guest kernel {digest(kernel)}, "
          f"memory {os.environ.get('MEMORY', '512M')}, vcpus 1", flush=True)
    subprocess.run([hypervisor, "--version"], check=True)


def prepare():
    shutil.copyfile("../out/initramfs.cpio", RAW)
    if digest(RAW) != BASELINE:
        sys.exit("raw image differs from the pinned reference")
    subprocess.run(["zstd", "-q", "--fast=5", str(RAW), "-o", str(CANDIDATE)], check=True)
    subprocess.run(["zstd", "-qd", str(CANDIDATE), "-o", str(DECODED)], check=True)
    for path in (RAW, CANDIDATE):
        print(f"{path.name}: {path.stat().st_size} bytes; sha256 {digest(path)}")
    host_details()
    subprocess.run(["zstd", "--version"], check=True)


if __name__ == "__main__":
    stage, = sys.argv[1:]
    if stage == "prepare":
        prepare()
    elif stage == "differential":
        subprocess.run([*CHECKER, RAW, DECODED], check=True)
    elif stage == "mutation":
        mutation(DECODED, RAW)
    elif stage == "benchmark":
        sys.exit(subprocess.call([sys.executable, "../scripts/bench-boot.py", "--paired-gate",
                                  "--gate", os.environ["VERIFY_GATE"], RAW, CANDIDATE]))
    else:
        sys.exit(f"unknown stage {stage}")
