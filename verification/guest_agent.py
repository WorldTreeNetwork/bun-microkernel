"""Price check: Mjolnir's boot agent in the image, plus the vsock device it serves.

Reference: the committed image (no agent) with no vsock device, copied to out/pre-agent.
Candidate: the rebuilt image with /bin/mjolnir-boot-agent and a vsock device, so pid 1
starts the agent beside Bun. The gate limits how much later Bun's hello and exit may
come; it does not ask for a gain.
"""
import hashlib
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

import agent_client
from boot_target import WORK
from fast_zstd import digest, host_details
from initcall_trim import BLACKLIST, check, require_no_new_kernel_records

OUT = Path("../out").resolve()
REPO = OUT.parent
# The raw archive pinned before the agent was added (boot_target.BASELINE until then).
PRE_AGENT = "82e9ba3989f6f0e9c97f87ec0a4e14e14adcdd3d4690f8ed6630b5a0fe5575e6"
PRE_ARCHIVE, PRE_IMAGE = OUT / "pre-agent/initramfs.cpio", OUT / "pre-agent/rootfs.ext4"
ARCHIVE, IMAGE, AGENT = OUT / "initramfs.cpio", OUT / "rootfs.ext4", OUT / "mjolnir-boot-agent"
# Relative to the repository, where boot.sh runs; Unix socket paths must stay short.
VSOCK = "out/agent.vsock"
COMMON = ["ROOT_MODE=pmem", f"INITCALL_BLACKLIST={BLACKLIST}"]
REFERENCE = [*COMMON, f"ROOTFS={PRE_IMAGE}", "AGENT_VSOCK="]
CANDIDATE = [*COMMON, f"ROOTFS={IMAGE}", f"AGENT_VSOCK={VSOCK}"]
NO_DEVICE = [*COMMON, f"ROOTFS={IMAGE}", "AGENT_VSOCK="]
WORKLOADS = ("hello", "fileio", "timer", "exit3", "kill", "fstree", "entropy")
BENCH = [sys.executable, "../scripts/bench-boot.py"]
DIGESTS = WORK / "images.sha256"


def launch(settings, workload, serial):
    env = dict(os.environ, SERIAL=str(serial), **dict(s.split("=", 1) for s in settings))
    if workload != "hello":
        env["APP"] = f"/app/workloads/{workload}.js"
    return subprocess.Popen(["sh", "../scripts/boot.sh"], env=env, stderr=subprocess.DEVNULL)


def boot(settings, workload, serial, require_result=True):
    proc = launch(settings, workload, serial)
    proc.wait(timeout=20)
    lines = serial.read_bytes().splitlines()
    if require_result and not any(
            line.startswith((b"bun-microkernel: exit ", b"bun-microkernel: signal "))
            for line in lines):
        sys.exit(f"{serial.name}: pid 1 reported no result")
    return serial


def agent_session(settings, serial):
    """Boot linger.js and send the requests Mjolnir sends a restored VM.

    Returns (replies or None, error text, console bytes)."""
    proc = launch(settings, "linger", serial)
    try:
        try:
            replies, error = agent_client.exercise(REPO / VSOCK), ""
        except Exception as e:  # any failure to reach or use the agent is a finding
            replies, error = None, f"{type(e).__name__}: {e}"
        proc.wait(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    return replies, error, serial.read_bytes()


def agent_failures(replies):
    if replies is None:
        return ["agent unreachable"]
    problems = []
    if replies["ping"].get("agent") != "boot":
        problems.append(f"ping: {replies['ping']}")
    if not (replies["reseed_entropy"].get("ok") and replies["reseed_entropy"].get("bytes") == 32):
        problems.append(f"reseed_entropy: {replies['reseed_entropy']}")
    if not replies["set_wall_time"].get("ok"):
        problems.append(f"set_wall_time: {replies['set_wall_time']}")
    return problems


def require_unchanged_images():
    if f"{digest(PRE_IMAGE)} {digest(IMAGE)}" != DIGESTS.read_text():
        sys.exit("guest writes reached a root image file")


def prepare():
    if digest(PRE_ARCHIVE) != PRE_AGENT:
        sys.exit("out/pre-agent/initramfs.cpio is not the pinned pre-agent build")
    built = OUT / "rootfs/bin/mjolnir-boot-agent"
    if not built.exists() or built.read_bytes() != AGENT.read_bytes():
        sys.exit("the rebuilt image does not contain out/mjolnir-boot-agent")
    DIGESTS.write_text(f"{digest(PRE_IMAGE)} {digest(IMAGE)}")
    print(f"reference archive: sha256 {PRE_AGENT} (pinned pre-agent build)")
    print(f"candidate archive: sha256 {digest(ARCHIVE)}")
    revision = (OUT / "mjolnir-boot-agent.revision").read_text().strip()
    print(f"agent: {AGENT.stat().st_size} bytes, sha256 {digest(AGENT)}, mjolnir {revision}")
    print(f"image growth: archive {PRE_ARCHIVE.stat().st_size} -> {ARCHIVE.stat().st_size} bytes")
    host_details()


def attribution():
    """When the agent answers after launch, and the reference's phase profile."""
    waits = []
    for i in range(5):
        proc = launch(CANDIDATE, "linger", WORK / f"attr-{i}.log")
        start = time.monotonic()
        try:
            _, waited = agent_client.wait_for_ping(REPO / VSOCK)
            waits.append(1000 * (time.monotonic() - start))
        finally:
            proc.wait(timeout=20)
    print(f"launch to first agent pong: median {statistics.median(waits):.1f} ms over 5 boots "
          f"(host polls every 2 ms; range {min(waits):.1f}-{max(waits):.1f})")
    sys.stdout.flush()
    subprocess.run([*BENCH, "--profile", "--rounds", "5", "--variant", "pre-agent", *REFERENCE,
                    "--variant", "agent", *CANDIDATE], check=True)


FSTREE = re.compile(rb"^fstree: (?:\S+ ){3}(/\S*)(.*?)\r?$", re.M)
CHANGED_FILES = {b"/init": OUT / "rootfs/init", b"/bin/mjolnir-boot-agent": AGENT,
                 b"/app/workloads/linger.js": REPO / "guest/workloads/linger.js",
                 # Added after this target's recorded run, by later reviewed changes.
                 b"/app/workloads/env.js": REPO / "guest/workloads/env.js",
                 b"/app/workloads/memtouch.js": REPO / "guest/workloads/memtouch.js",
                 b"/etc/hosts": OUT / "rootfs/etc/hosts"}
# What pid 1 copies to /etc/resolv.conf when the kernel has no ip= option.
GENERATED = {b"/etc/resolv.conf": b"#MANUAL\n"}
ADDED = 6  # the agent, linger.js, env.js, memtouch.js, /etc/hosts and /etc/resolv.conf


def fstree_difference(reference, candidate):
    """Problems with the candidate's file listing, allowing only the intended changes: the
    new pid 1, the added agent and the added workloads, each matching the bytes the build
    produced."""
    def entries(path):
        return {m[1]: m[0].rstrip(b"\r") for m in FSTREE.finditer(path.read_bytes())}
    ref, cand = entries(reference), entries(candidate)
    problems = [f"{p.decode()} differs" for p in ref.keys() | cand.keys()
                if ref.get(p) != cand.get(p) and p not in CHANGED_FILES and p not in GENERATED]
    for path, source in CHANGED_FILES.items():
        line = cand.get(path, b"")
        if not line.endswith(f" {source.stat().st_size} {digest(source)}".encode()):
            problems.append(f"{path.decode()} does not match {source.name}: {line!r}")
    for path, content in GENERATED.items():
        line = cand.get(path, b"")
        if not line.endswith(f" {len(content)} {hashlib.sha256(content).hexdigest()}".encode()):
            problems.append(f"{path.decode()} is not the expected generated file: {line!r}")
    if not cand or len(cand) != len(ref) + ADDED:
        problems.append(f"expected {ADDED} added entries, got {len(ref)} -> {len(cand)}")
    return problems


def differential():
    for workload in WORKLOADS:
        reference = boot(REFERENCE, workload, WORK / f"ref-{workload}.log")
        candidate = boot(CANDIDATE, workload, WORK / f"cand-{workload}.log")
        bare = boot(NO_DEVICE, workload, WORK / f"bare-{workload}.log")
        if workload == "fstree":
            problems = fstree_difference(reference, candidate) + fstree_difference(reference, bare)
            if problems:
                sys.exit(f"fstree: {problems}")
            print("fstree: listings equal except the new /init, the added agent, the added "
                  "workloads, /etc/hosts and the generated /etc/resolv.conf, each as expected")
            continue
        result = check(reference, candidate, bare)
        if result.returncode:
            sys.exit(f"{workload}: {result.stdout}{result.stderr}")
        print(f"{workload}: {result.stdout.strip()}")
    require_no_new_kernel_records(sorted(WORK.glob("ref-*.log")),
                                  sorted([*WORK.glob("cand-*.log"), *WORK.glob("bare-*.log")]))
    replies, error, console = agent_session(CANDIDATE, WORK / "cand-agent.log")
    problems = agent_failures(replies)
    if problems:
        sys.exit(f"agent check failed: {problems} {error}")
    for name, reply in replies.items():
        print(f"agent {name}: {reply}")
    if b"linger: done" not in console or b"bun-microkernel: exit 0" not in console:
        sys.exit("linger.js did not finish cleanly while the agent was in use")
    print("agent answered ping, reseed_entropy (32 bytes credited) and set_wall_time while Bun ran")
    replies, error, _ = agent_session(NO_DEVICE, WORK / "bare-agent.log")
    if replies is not None:
        sys.exit("an agent answered on a VM with no vsock device")
    print(f"without a vsock device no agent answers ({error})")
    require_unchanged_images()
    print("both root images unchanged after every workload")


def mutation():
    log = (WORK / "cand-exit3.log").read_bytes()
    mutant = WORK / "mutant.log"
    mutant.write_bytes(log.replace(b"bun-microkernel: exit 3", b"bun-microkernel: exit 0", 1))
    result = check(WORK / "ref-exit3.log", mutant)
    if mutant.read_bytes() == log or result.returncode != 1:
        sys.exit(f"expected a log mismatch, got {result.returncode}: {result.stdout}{result.stderr}")
    print("checker rejected a log with a changed exit status")
    listing = (WORK / "cand-fstree.log").read_bytes()
    line = next(l for l in listing.splitlines() if b" /usr/lib/libc.so.6 " in l)
    tampered = WORK / "mutant-fstree.log"
    tampered.write_bytes(listing.replace(line, line[:-1] + (b"0" if line[-1:] != b"0" else b"1"), 1))
    if not fstree_difference(WORK / "ref-fstree.log", tampered):
        sys.exit("fstree check accepted a listing with a changed libc hash")
    print("fstree check rejected a listing with one changed library hash")
    # A real candidate boot whose kernel lacks the virtio-vsock transport: the device is
    # attached and the agent starts, but it cannot listen. The agent check must fail.
    broken = [*COMMON, f"ROOTFS={IMAGE}", f"AGENT_VSOCK={VSOCK}",
              f"INITCALL_BLACKLIST={BLACKLIST},virtio_vsock_init"]
    replies, error, _ = agent_session(broken, WORK / "mutant-agent.log")
    if not agent_failures(replies):
        sys.exit("agent check accepted a boot without the vsock transport")
    print(f"agent check rejected a real boot without the vsock transport ({error})")


def benchmark():
    logs = WORK / "bench-logs"
    code = subprocess.call([*BENCH, "--paired-gate", "--gate", os.environ["VERIFY_GATE"],
                            "--logs", logs, "--variant", "pre-agent", *REFERENCE,
                            "--variant", "agent", *CANDIDATE])
    sys.stdout.flush()
    kept = sorted(logs.glob("*.log"))
    result = check(WORK / "ref-hello.log", *kept)
    if result.returncode or not kept:
        sys.exit(f"benchmark boots disagree with the reference: {result.stdout}{result.stderr}")
    print(f"every measured boot checked against the reference: {result.stdout.strip()}")
    require_no_new_kernel_records([*logs.glob("*-ref-*.log"), *WORK.glob("ref-*.log")],
                                  sorted(logs.glob("*-cand.log")))
    require_unchanged_images()
    sys.exit(code)


def promote():
    defaults = Path("../scripts/defaults.sh")
    text = defaults.read_text()
    current = re.search(r"^AGENT_VSOCK_DEFAULT=(.*)$", text, re.M)
    if current is None:
        sys.exit("unexpected scripts/defaults.sh")
    defaults.write_text(text.replace(current[0], f"AGENT_VSOCK_DEFAULT={VSOCK}"))
    print(f"scripts/defaults.sh now sets AGENT_VSOCK_DEFAULT={VSOCK}")
    target = Path("boot_target.py")
    pinned = target.read_text()
    target.write_text(pinned.replace(f'BASELINE = "{PRE_AGENT}"', f'BASELINE = "{digest(ARCHIVE)}"'))
    print(f"boot_target.BASELINE re-pinned to the agent build {digest(ARCHIVE)}")


if __name__ == "__main__":
    stage, = sys.argv[1:]
    stages = {f.__name__: f for f in
              (prepare, attribution, differential, mutation, benchmark, promote)}
    if stage not in stages:
        sys.exit(f"unknown stage {stage}")
    stages[stage]()
