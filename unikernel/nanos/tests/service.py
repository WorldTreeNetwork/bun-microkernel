"""Exercise a disposable Nanos service image on a host-only TAP, then cold-restart it."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
from statistics import quantiles
import ssl
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
os.chdir(ROOT)
NANOS = Path("out/nanos")
HOST = "192.0.2.1"
GUEST = "192.0.2.2"


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"tls fixture")

    def log_message(self, *args):
        pass


def build_fixture(work):
    cert, key = work / "cert.pem", work / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=service-test", "-addext", f"subjectAltName=IP:{HOST},DNS:service.test",
                    "-keyout", key, "-out", cert], check=True, stderr=subprocess.DEVNULL)
    manifest = (NANOS / "bun.manifest").read_text()
    section = "checks:(children:("
    assert manifest.count(section) == 1
    probe = Path(__file__).with_name("service.js").resolve()
    manifest = manifest.replace(section, f"{section}\nservice.js:(contents:(host:{probe}))\n"
                                f"service-ca.pem:(contents:(host:{cert}))")
    stock = make_image(work / "service.img", manifest)
    resolver = work / "resolv.conf"
    resolver.write_text(f"nameserver {HOST}\n")
    section = "etc:(children:("
    assert manifest.count(section) == 1
    manifest = manifest.replace(section, f"{section}\nresolv.conf:(contents:(host:{resolver}))")
    configured = make_image(work / "configured.img", manifest)
    return stock, configured, cert, key


def make_image(image, manifest):
    subprocess.run([NANOS / "mkfs", "-b", NANOS / "boot.img", "-k", NANOS / "kernel.img", image],
                   input=manifest, text=True, check=True, stdout=subprocess.DEVNULL)
    unit = 2 * 1024 * 1024
    os.truncate(image, (image.stat().st_size + unit - 1) // unit * unit)
    return image


def request(conn, path, body):
    conn.request("POST", path, body)
    response = conn.getresponse()
    if response.status != 200:
        raise RuntimeError(f"HTTP {response.status}")
    return response.read()


def echo_batch(start_index):
    # Keep each client's connection open across its 16 requests.
    conn = HTTPConnection(GUEST, 8080, timeout=5)
    latencies = []
    try:
        for index in range(start_index, start_index + 16):
            body = index.to_bytes(4, "big") + bytes([index % 251]) * 8192
            start = time.monotonic()
            if request(conn, "/", body) != body:
                raise RuntimeError(f"wrong response for request {index}")
            latencies.append((time.monotonic() - start) * 1000)
    finally:
        conn.close()
    return latencies


def boot(image, serial, cpus, kill, seconds):
    serial.unlink(missing_ok=True)
    words = ("arguments.1=/app/checks/service.js environment.BUN_APP=/app/checks/service.js "
             f"ipaddr={GUEST} netmask=255.255.255.0 gateway={HOST}")
    cmd = ["cloud-hypervisor", "--kernel", NANOS / "kernel.img", "--pmem",
           f"file={image},discard_writes=on", "--net", "tap=nanos-test", "--cpus", f"boot={cpus}",
           "--memory", "size=512M", "--serial", f"file={serial}", "--console", "off",
           "--cmdline", words]
    with subprocess.Popen(cmd) as vm:
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and vm.poll() is None:
                if serial.exists() and "service ready" in serial.read_text().splitlines():
                    break
                time.sleep(0.02)
            else:
                raise RuntimeError(f"service failed to become ready; see {serial}")
            start = time.monotonic()
            latencies = []
            with ThreadPoolExecutor(max_workers=16) as pool:
                while True:
                    start_index = len(latencies)
                    for batch in pool.map(echo_batch, range(start_index, start_index + 256, 16)):
                        latencies.extend(batch)
                    if time.monotonic() - start >= seconds:
                        break
            if kill:
                vm.kill()
                if vm.wait(timeout=5) != -9:
                    raise RuntimeError("expected forced VMM exit")
            else:
                conn = HTTPConnection(GUEST, 8080, timeout=5)
                try:
                    stopped = request(conn, "/stop", b"") == b"stopping"
                finally:
                    conn.close()
                if not stopped or vm.wait(timeout=5) != 0:
                    raise RuntimeError("graceful shutdown failed")
                if "bun-microkernel: exit 0" not in serial.read_text().splitlines():
                    raise RuntimeError("missing guest exit report")
        finally:
            if vm.poll() is None:
                vm.kill()
    p99 = quantiles(latencies, n=100)[98]
    print(f"{serial.name}: TLS controls and explicit DNS passed; {len(latencies)} echoes, "
          f"client p99 {p99:.1f} ms", flush=True)
    return "default hostname fetch passed" in serial.read_text().splitlines()


def main():
    out = ROOT / "out/readiness"
    out.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="service-", dir=out))
    print(f"serial logs: {out}", flush=True)
    with tempfile.TemporaryDirectory(dir=out) as directory:
        image, configured, cert, key = build_fixture(Path(directory))
        digest = sha256(image.read_bytes()).digest()
        default_dns = []
        # The explicit resolver exercises DNS without modifying the shipped guest configuration.
        dns_cmd = ["dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null", "--no-resolv",
                   "--no-hosts", "--port=53", f"--listen-address={HOST}", "--bind-interfaces",
                   f"--address=/service.test/{HOST}"]
        with HTTPServer((HOST, 8443), Fixture) as server, subprocess.Popen(dns_cmd) as dns:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                for name, cpus, kill in [("kill", 1, True), ("restart", 1, False), ("smp", 2, False)]:
                    resolved = boot(image, out / f"service-{name}.log", cpus, kill, 60 if name == "smp" else 0)
                    default_dns.append(resolved)
                    if sha256(image.read_bytes()).digest() != digest:
                        raise RuntimeError("host image changed")
                if not boot(configured, out / "service-resolver.log", 1, False, 0):
                    raise RuntimeError("hostname fetch failed even with /etc/resolv.conf")
            finally:
                dns.terminate()
                server.shutdown()
        if not all(default_dns):
            raise SystemExit(f"default hostname fetch passed {sum(default_dns)}/{len(default_dns)} boots")


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside-netns"]:
        main()
    else:
        # Only namespace/TAP setup needs privilege. The fixture and VMM run as the caller.
        setup = """set -eu
sysctl -q -w net.ipv4.ip_unprivileged_port_start=0
ip link set lo up
ip tuntap add dev nanos-test mode tap user "$1"
ip addr add 192.0.2.1/24 dev nanos-test
ip link set nanos-test up
exec setpriv --reuid "$1" --regid "$2" --init-groups "$3" "$4" --inside-netns"""
        status = subprocess.run(["sudo", "-n", "unshare", "--net", "sh", "-c", setup, "setup",
                        str(os.getuid()), str(os.getgid()), sys.executable, __file__])
        raise SystemExit(status.returncode)
