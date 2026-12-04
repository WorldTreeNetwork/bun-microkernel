#!/usr/bin/env python3
"""Write a newc cpio archive. Device nodes are headers only, so the host needs no CAP_MKNOD."""

import os
import stat
import sys


def align(n):
    return (4 - (n % 4)) % 4


def header(ino, mode, filesize, namesize, major, minor):
    # newc: 6-byte magic, then 13 fields of 8 hex digits. 110 bytes.
    fields = [ino, mode, 0, 0, 1, 0, filesize, major, minor, major, minor, namesize, 0]
    body = "".join(f"{field:08X}" for field in fields).encode("ascii")
    return b"070701" + body


def emit(out, ino, name, mode, data=b"", major=0, minor=0):
    raw = name.encode("ascii") + b"\0"
    blob = header(ino, mode, len(data), len(raw), major, minor) + raw
    out.write(blob)
    out.write(b"\0" * align(len(blob)))
    if data:
        out.write(data)
        out.write(b"\0" * align(len(data)))


def add_tree(out, ino, host):
    for dirpath, dirnames, filenames in os.walk(host, followlinks=False):
        dirnames.sort()
        filenames.sort()
        rel = os.path.relpath(dirpath, host)
        guest_dir = "" if rel == "." else rel.replace(os.sep, "/")
        if guest_dir:
            ino += 1
            emit(out, ino, guest_dir, stat.S_IFDIR | 0o755)

        linked_dirs = []
        for name in dirnames:
            host_path = os.path.join(dirpath, name)
            if os.path.islink(host_path):
                linked_dirs.append(name)
                guest_path = name if not guest_dir else guest_dir + "/" + name
                ino += 1
                emit(out, ino, guest_path, stat.S_IFLNK | 0o777, os.readlink(host_path).encode("utf-8"))
        for name in linked_dirs:
            dirnames.remove(name)

        for name in filenames:
            host_path = os.path.join(dirpath, name)
            guest_path = name if not guest_dir else guest_dir + "/" + name
            st = os.lstat(host_path)
            ino += 1
            if stat.S_ISLNK(st.st_mode):
                emit(out, ino, guest_path, stat.S_IFLNK | 0o777, os.readlink(host_path).encode("utf-8"))
            elif stat.S_ISREG(st.st_mode):
                with open(host_path, "rb") as fh:
                    emit(out, ino, guest_path, stat.S_IFREG | (st.st_mode & 0o777), fh.read())
            else:
                sys.stderr.write(f"skip {host_path}\n")
    return ino


def main():
    root, dest = sys.argv[1], sys.argv[2]
    ino = 0
    with open(dest, "wb") as out:
        ino += 1
        emit(out, ino, ".", stat.S_IFDIR | 0o755)
        ino = add_tree(out, ino, root)
        ino += 1
        emit(out, ino, "dev", stat.S_IFDIR | 0o755)
        ino += 1
        emit(out, ino, "dev/console", stat.S_IFCHR | 0o600, major=5, minor=1)
        emit(out, ino, "TRAILER!!!", 0)


if __name__ == "__main__":
    main()
