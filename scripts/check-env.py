#!/usr/bin/env python3
"""Boot the image with MJ_ENV=vsock and check /init's environment handoff end to end.

Plays the host side of vsock port 5100 (Cloud Hypervisor forwards a guest connection to
CID 2 port P to the Unix socket <vsock socket>_P) and checks Bun's environment, or the
exit 78 and the absence of values on the console for each rejected case. Pass --net to
also boot with a virtio-net device and an ip= word carrying DNS servers (needs sudo -n,
because Cloud Hypervisor creates the TAP device)."""
import json, os, socket, struct, subprocess, sys, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import features

os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
KERNEL = os.environ.get("KERNEL", "/var/lib/mjolnir/vmlinux-ch")
CH = os.environ.get("CLOUD_HYPERVISOR", "/usr/local/bin/cloud-hypervisor")
VSOCK = "out/env.vsock"
SERIAL = "out/env-serial.log"
TABLE = features.load()
BASE = (features.default_cmdline(TABLE, "pmem-root") + " initcall_blacklist="
        + features.defaults()["INITCALL_BLACKLIST_DEFAULT"])
SECRET = "s3cret-VALUE-must-not-leak"


def frame(pairs, extra=b"", body_len=None):
    body = struct.pack(">H", len(pairs))
    for k, v in pairs:
        k, v = k.encode(), v.encode() if isinstance(v, str) else v
        body += struct.pack(">HI", len(k), len(v)) + k + v
    return b"MJE1" + struct.pack(">I", len(body) if body_len is None else body_len) + body + extra


def serve(payload, hold=False):
    path = VSOCK + "_5100"
    if os.path.exists(path):
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def run():
        srv.settimeout(30)
        try:
            conn, _ = srv.accept()
        except OSError:
            return
        srv.close()
        os.unlink(path)
        if payload is not None:
            conn.sendall(payload)
        if hold:
            time.sleep(8)
        conn.close()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return srv


def boot(words, app="/app/workloads/env.js", net=False):
    for p in (VSOCK, SERIAL):
        if os.path.exists(p):
            os.unlink(p)
    # Created here so the log stays readable when the hypervisor runs under sudo.
    open(SERIAL, "w").close()
    cmdline = f"{BASE} {words} BUN_APP={app}".strip()
    problems = features.violations(TABLE, cmdline, ["serial", "pmem", "vsock"] + ["net"] * net)
    if problems:
        sys.exit(f"kernel/features.toml refuses this boot: {problems}")
    cmd = [CH, "--kernel", KERNEL, "--pmem", "file=out/rootfs.ext4,discard_writes=on",
           "--vsock", f"cid=3,socket={VSOCK}",
           "--cmdline", cmdline, "--cpus", "boot=1",
           "--memory", "size=512M", "--serial", f"file={SERIAL}", "--console", "off"]
    if net:
        cmd = ["sudo", "-n"] + cmd + ["--net", "tap=mjenvtest0,ip=10.123.0.1,mask=255.255.255.0"]
    t0 = time.monotonic()
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
    return open(SERIAL, errors="replace").read(), time.monotonic() - t0


def env_of(log):
    for line in log.splitlines():
        if line.startswith("bun-microkernel: env "):
            return dict(json.loads(line[len("bun-microkernel: env "):]))
    return None


failures = 0


def check(name, ok, log=""):
    global failures
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        failures += 1
        print("\n".join("     | " + l for l in log.splitlines()[-12:]))


# Without MJ_ENV: the environment /init gave Bun before this change.
log, _ = boot("FOO_FROM_CMDLINE=1")
env = env_of(log)
check("no MJ_ENV: legacy environment", env is not None and env.get("TMPDIR") == "/tmp"
      and env.get("FOO_FROM_CMDLINE") == "1" and "exit 0" in log, log)

# A frame with tricky values: exactly PATH, HOME, BUN_APP and the pairs.
pairs = [("API_KEY", SECRET), ("MULTI", "a\nb\n"), ("EQ", "x=y=="), ("EMPTY", ""),
         ("UNI", "héllo \U0001F600")]
srv = serve(frame(pairs))
log, _ = boot("MJ_ENV=vsock FOO_FROM_CMDLINE=1")
want = {"PATH": "/bin", "HOME": "/root", "BUN_APP": "/app/workloads/env.js", **dict(pairs)}
check("vsock: exact environment", env_of(log) == want and "exit 0" in log, log)

srv = serve(frame([]))
log, _ = boot("MJ_ENV=vsock")
check("vsock: empty map", env_of(log) == {"PATH": "/bin", "HOME": "/root",
      "BUN_APP": "/app/workloads/env.js"} and "exit 0" in log, log)

srv = serve(frame([("HOME", "/srv")]))
log, _ = boot("MJ_ENV=vsock")
check("vsock: HOME pair replaces default", env_of(log) == {"PATH": "/bin", "HOME": "/srv",
      "BUN_APP": "/app/workloads/env.js"}, log)

rejects = [
    ("trailing byte", frame([("API_KEY", SECRET)], extra=b"\0"), "trailing data"),
    ("short frame", frame([("API_KEY", SECRET)])[:-3], "short frame"),
    ("reserved key", frame([("API_KEY", SECRET), ("LD_PRELOAD", "/x")]), "reserved key"),
    ("duplicate key", frame([("API_KEY", SECRET), ("API_KEY", "2")]), "duplicate key"),
    ("bad UTF-8", frame([("API_KEY", SECRET), ("B", b"\xed\xa0\x80")]), "bad value"),
    ("oversized", frame([("API_KEY", SECRET)], body_len=70000), "body too large"),
]
for name, payload, reason in rejects:
    srv = serve(payload)
    log, _ = boot("MJ_ENV=vsock")
    check(f"vsock: {name} exits 78 without values",
          f"env: {reason}" in log and "exit 78" in log and SECRET not in log
          and "bun-microkernel: env [" not in log, log)

log, _ = boot("MJ_ENV=vsock")  # nobody listening
check("vsock: no listener exits 78", "env: connect" in log and "exit 78" in log, log)

srv = serve(None, hold=True)
log, secs = boot("MJ_ENV=vsock")
check(f"vsock: silent host times out ({secs:.1f}s)", "env: timeout" in log
      and "exit 78" in log, log)

log, _ = boot("MJ_ENV=blk")
check("unknown MJ_ENV exits 78", "env: unknown MJ_ENV" in log and "exit 78" in log, log)

if "--net" in sys.argv:
    srv = serve(frame([]))
    log, _ = boot("MJ_ENV=vsock ip=10.123.0.2::10.123.0.1:255.255.255.0::eth0:off:8.8.8.8:1.1.1.1",
                  net=True)
    check("net: dns.getServers and localhost",
          'bun-microkernel: dns ["8.8.8.8","1.1.1.1"]' in log
          and "bun-microkernel: localhost 127.0.0.1" in log, log)

print(f"{failures} failed")
sys.exit(1 if failures else 0)
