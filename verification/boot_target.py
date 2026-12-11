"""Adapters for the recorded Bun 1.4.5 image on the Mjolnir host.

BASELINE is the raw archive built from the reviewed tree that added memtouch.js for the
guest-thp target. That re-pin, made by hand before the target's recorded run, also takes
in the vsock environment handoff (new pid 1 and env.js), which had changed the image
without a re-pin. Earlier reports name 1154ba61… (agent and linger.js), 82e9ba39… (before
the agent), 88fa3d1d… (corpus without entropy.js) and a52a6c60… (hello only).
"""
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

BASELINE = "ae84b30c238aa5fcdf2372cdc602f5c6c33f77ae7a1f1597f6528049e771dbe8"
WORK = Path(os.environ["VERIFY_WORK"])
REFERENCE = WORK / "reference.cpio"
GZIP = WORK / "initramfs.cpio.gz"
RAW = WORK / "initramfs.cpio"
CHECKER = ["lean", "+leanprover/lean4:v4.35.0", "-DwarningAsError=true", "--run", "Archive.lean"]


def prepare():
    shutil.copyfile("../out/initramfs.cpio.gz", GZIP)
    shutil.copyfile("../out/initramfs.cpio", RAW)
    with gzip.open(GZIP, "rb") as source, REFERENCE.open("wb") as dest:
        shutil.copyfileobj(source, dest)
    with REFERENCE.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != BASELINE:
        sys.exit(f"reference differs from recorded pre-change archive: {digest}")
    print(f"decoded reference sha256 {digest}")


def mutation(candidate=RAW, reference=REFERENCE):
    mutant = WORK / "mutant.cpio"
    shutil.copyfile(candidate, mutant)
    with mutant.open("r+b") as f:
        value = f.read(1)[0]
        f.seek(0)
        f.write(bytes([value ^ 1]))
    check = subprocess.run([*CHECKER, reference, mutant], capture_output=True, text=True)
    if check.returncode != 1 or check.stderr.strip() != "archive bytes differ":
        sys.exit(f"expected archive mismatch, got {check.returncode}: {check.stdout}{check.stderr}")
    print("checker rejected one changed byte")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    if stage == "prepare":
        prepare()
    elif stage == "differential":
        subprocess.run([*CHECKER, REFERENCE, RAW], check=True)
    elif stage == "mutation":
        mutation()
    elif stage == "benchmark":
        subprocess.run([sys.executable, "../scripts/bench-boot.py", GZIP, RAW], check=True)
    else:
        sys.exit(f"unknown stage {stage}")
