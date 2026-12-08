"""Talk to Mjolnir's guest agent through Cloud Hypervisor's vsock Unix socket.

Frames match Mjolnir.Vsock.Protocol: one channel byte, a big-endian u32 length, then
JSON. The agent may send unsolicited frames (boot_status), so replies are matched by id.
"""
import json
import secrets
import socket
import struct
import time

PORT = 5000


def _read_frame(conn):
    head = b""
    while len(head) < 5:
        chunk = conn.recv(5 - len(head))
        if not chunk:
            raise ConnectionError("agent closed the connection")
        head += chunk
    _, length = struct.unpack(">BI", head)
    body = b""
    while len(body) < length:
        chunk = conn.recv(length - len(body))
        if not chunk:
            raise ConnectionError("agent closed the connection mid-frame")
        body += chunk
    return json.loads(body)


def request(path, message, timeout=2.0):
    """Send one request on a fresh connection and return the reply carrying its id."""
    message = {"id": secrets.token_hex(8), **message}
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(timeout)
        conn.connect(str(path))
        conn.sendall(f"CONNECT {PORT}\n".encode())
        line = b""
        while not line.endswith(b"\n"):
            chunk = conn.recv(1)
            if not chunk:
                raise ConnectionError("hypervisor closed the vsock connection")
            line += chunk
        if not line.startswith(b"OK"):
            raise ConnectionError(f"vsock connect refused: {line!r}")
        body = json.dumps(message).encode()
        conn.sendall(struct.pack(">BI", 0, len(body)) + body)
        while True:
            reply = _read_frame(conn)
            if reply.get("id") == message["id"]:
                return reply


def wait_for_ping(path, deadline_s=10.0):
    """Ping until the agent answers. Returns (reply, seconds waited)."""
    start = time.monotonic()
    seen = set()
    while True:
        try:
            return request(path, {"type": "ping"}, timeout=0.5), time.monotonic() - start
        except (OSError, ConnectionError, ValueError) as e:
            seen.add(f"{type(e).__name__}: {e}")
            if time.monotonic() - start > deadline_s:
                raise ConnectionError(f"no pong within {deadline_s:.0f} s; errors seen: "
                                      f"{sorted(seen)}") from None
            time.sleep(0.002)


def exercise(path):
    """The requests Mjolnir sends a restored VM, in its order. Returns name -> reply."""
    replies = {}
    replies["ping"], _ = wait_for_ping(path)
    replies["get_vmgenid"] = request(path, {"type": "get_vmgenid"})
    replies["reseed_entropy"] = request(path, {"type": "reseed_entropy",
                                               "seed_hex": secrets.token_hex(32)})
    now = time.time_ns()
    replies["set_wall_time"] = request(path, {"type": "set_wall_time",
                                              "realtime_secs": now // 10**9,
                                              "realtime_nsec": now % 10**9})
    return replies
