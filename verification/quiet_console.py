"""Compare the quiet kernel command line with the verbose one on the pinned boot image."""
import os
from pathlib import Path
import subprocess
import sys

from boot_target import BASELINE, RAW, WORK
from fast_zstd import digest, host_details

REFERENCE_CMDLINE = "console=ttyS0 reboot=k panic=1 rdinit=/init"
CANDIDATE_CMDLINE = REFERENCE_CMDLINE + " quiet"
REFERENCE_LOG = WORK / "verbose.log"
CANDIDATE_LOG = WORK / "quiet.log"
CHECKER = ["lean", "+leanprover/lean4:v4.35.0", "-DwarningAsError=true", "--run", "Console.lean"]
HELLO = b"bun-microkernel: hello"


def boot(cmdline, serial):
    env = dict(os.environ, ROOT_MODE="initramfs", INITRAMFS=str(RAW), SERIAL=str(serial),
               CMDLINE=cmdline)
    subprocess.run(["sh", "../scripts/boot.sh"], env=env, check=True, timeout=20,
                   stderr=subprocess.DEVNULL)
    log = serial.read_bytes()
    if HELLO not in log or b"bun-microkernel: exit 0" not in log.splitlines():
        sys.exit(f"{cmdline!r}: guest did not finish cleanly")
    print(f"{serial.name}: {len(log)} serial bytes with {cmdline!r}")


def mutation():
    log = CANDIDATE_LOG.read_bytes()
    mutants = {
        "one changed program byte": log.replace(HELLO, b"bun-microkernel: hellp", 1),
        "a dropped program line": b"".join(
            line for line in log.splitlines(keepends=True) if HELLO not in line),
    }
    for name, data in mutants.items():
        mutant = WORK / "mutant.log"
        mutant.write_bytes(data)
        check = subprocess.run([*CHECKER, REFERENCE_LOG, mutant], capture_output=True, text=True)
        if data == log or check.returncode != 1 or not check.stderr.startswith("program output differs"):
            sys.exit(f"expected mismatch for {name}, got {check.returncode}: "
                     f"{check.stdout}{check.stderr}")
        print(f"checker rejected {name}")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    if stage == "prepare":
        Path(RAW).write_bytes(Path("../out/initramfs.cpio").read_bytes())
        if digest(RAW) != BASELINE:
            sys.exit("raw image differs from the pinned reference")
        print(f"{RAW.name}: {RAW.stat().st_size} bytes; sha256 {digest(RAW)}")
        host_details()
    elif stage == "differential":
        boot(REFERENCE_CMDLINE, REFERENCE_LOG)
        boot(CANDIDATE_CMDLINE, CANDIDATE_LOG)
        subprocess.run([*CHECKER, REFERENCE_LOG, CANDIDATE_LOG], check=True)
    elif stage == "mutation":
        mutation()
    elif stage == "benchmark":
        common = ["ROOT_MODE=initramfs", f"INITRAMFS={RAW}"]
        sys.exit(subprocess.call([
            sys.executable, "../scripts/bench-boot.py", "--paired-gate",
            "--gate", os.environ["VERIFY_GATE"],
            "--variant", "verbose", *common, f"CMDLINE={REFERENCE_CMDLINE}",
            "--variant", "quiet", *common, f"CMDLINE={CANDIDATE_CMDLINE}"]))
    else:
        sys.exit(f"unknown stage {stage}")
