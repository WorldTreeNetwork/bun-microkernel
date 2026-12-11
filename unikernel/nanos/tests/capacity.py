"""Boot the normal Nanos launcher under bounded fan-out and a guest memory sweep."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "out/readiness"
APPS = {"main": ("/app/main.js", "bun-microkernel: hello sum=10 bun="),
        "memtouch": ("/app/workloads/memtouch.js", "memtouch: chunks=48 bytes=201326592 sum=6266880")}


def boot(directory, app, memory, name):
    serial = directory / f"{name}.log"
    path, marker = APPS[app]
    env = dict(os.environ, SERIAL=str(serial), APP=path, MEMORY=f"{memory}M")
    start = time.monotonic()
    try:
        result = subprocess.run(["sh", "unikernel/nanos/boot.sh"], cwd=ROOT, env=env,
                                timeout=10, capture_output=True)
        status = f"vmm={result.returncode}"
    except subprocess.TimeoutExpired:
        status = "timeout"
    lines = serial.read_text(errors="replace").splitlines() if serial.exists() else []
    passed = status == "vmm=0" and any(line.startswith(marker) for line in lines) and (
        "bun-microkernel: exit 0" in lines)
    return passed, f"{name}: {'pass' if passed else 'FAIL'} {status} {(time.monotonic()-start)*1000:.0f}ms"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="capacity-", dir=OUT))
    print(f"serial logs: {directory}", flush=True)
    failed = False
    for memory in [128, 256, 384, 512]:
        for app in APPS:
            passed, message = boot(directory, app, memory, f"{app}-{memory}M")
            print(message, flush=True)
            failed |= not passed
    for wave in range(4):
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [pool.submit(boot, directory, "main", 512, f"burst-{wave}-{i}") for i in range(8)]
            for job in jobs:
                passed, message = job.result()
                print(message, flush=True)
                failed |= not passed
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
