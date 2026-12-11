#!/usr/bin/env python3
"""Run every corpus program on the Linux guest and on Nanos, and compare what each printed.

Kernel records are dropped from both logs: lines that start with a bracketed timestamp.
Everything else is the program's own output plus, on Linux, PID 1's exit line.
Prints one row per program and the differing lines. Exit status 1 if any program differs.

Logs are kept in out/corpus-compare/{linux,nanos}/<name>.log.
"""
import difflib
import glob
import os
import re
import subprocess
import sys

TOP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(TOP)
OUT = "out/corpus-compare"
TIMEOUT = float(os.environ.get("TIMEOUT", "30"))
KERNEL_RECORD = re.compile(rb"^\[ *\d+\.\d+\] ")


def program_lines(path):
    with open(path, "rb") as f:
        data = f.read().replace(b"\r", b"")
    return [l.decode("utf-8", "replace") for l in data.split(b"\n")
            if l and not KERNEL_RECORD.match(l)]


def boot(kind, app, log):
    env = dict(os.environ, APP=app, SERIAL=log)
    if kind == "linux":
        env.update(AGENT_VSOCK="")
        cmd = ["sh", "scripts/boot.sh"]
    else:
        cmd = ["sh", "unikernel/nanos/boot.sh"]
    try:
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=TIMEOUT)
        return True
    except subprocess.TimeoutExpired:
        return False


def main():
    apps = ["/app/main.js"] + sorted("/app/workloads/" + os.path.basename(p)
                                     for p in glob.glob("guest/workloads/*.js"))
    only = sys.argv[1:]
    differing = 0
    for app in apps:
        name = os.path.basename(app)[:-3]
        if only and name not in only:
            continue
        lines = {}
        finished = {}
        for kind in ("linux", "nanos"):
            os.makedirs(f"{OUT}/{kind}", exist_ok=True)
            log = f"{OUT}/{kind}/{name}.log"
            if os.path.exists(log):
                os.remove(log)
            finished[kind] = boot(kind, app, log)
            lines[kind] = program_lines(log) if os.path.exists(log) else []
        same = lines["linux"] == lines["nanos"] and all(finished.values())
        note = "" if all(finished.values()) else "  (timed out: %s)" % ", ".join(
            k for k, v in finished.items() if not v)
        print(f"{name:10} {'same' if same else 'DIFFERENT':9} linux {len(lines['linux']):3} lines, "
              f"nanos {len(lines['nanos']):3} lines{note}")
        if not same:
            differing += 1
            diff = list(difflib.unified_diff(lines["linux"], lines["nanos"], "linux", "nanos",
                                             lineterm="", n=0))
            for d in diff[2:42]:
                print("    " + d[:200])
            if len(diff) > 42:
                print(f"    ... {len(diff) - 42} more diff lines")
    return 1 if differing else 0


if __name__ == "__main__":
    sys.exit(main())
