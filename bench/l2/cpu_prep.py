#!/usr/bin/env python3
"""Check CPU_PREP on adjacent ranges of a single Nouveau GEM object."""

import fcntl
import mmap
import os
import statistics
import struct
import time
from pathlib import Path

GEM_NEW = 0xC0306480
CPU_PREP = 0x40086482
CPU_FINI = 0x40046483
GART = 4
COHERENT = 16
WRITE = 4
LAYOUT = struct.Struct("=IIQQQIIII")


def render_node():
    for path in Path("/sys/class/drm").glob("renderD*"):
        if (path / "device/driver").resolve().name == "nouveau":
            return "/dev/dri/" + path.name
    raise RuntimeError("Nouveau not available")


def allocate(fd, domain, size):
    request = LAYOUT.pack(0, domain, size, 0, 0, 0, 0, 0, 4096)
    result = LAYOUT.unpack(fcntl.ioctl(fd, GEM_NEW, request))
    handle, _, length, _, offset = result[:5]
    if length != size or not offset:
        raise RuntimeError("Unexpected GEM layout")
    return handle, mmap.mmap(fd.fileno(), size, flags=mmap.MAP_SHARED, offset=offset)


def check(domain, size, finish, sparse):
    # Read a neighbouring range as another suballocation would. Neither
    # allocator reuse nor GPU work can explain a change to the original data.
    failed = 0
    lost = 0
    latencies = []
    with open(render_node(), "r+b", buffering=0) as fd:
        handle, mapping = allocate(fd, domain, size)
        write = struct.pack("=II", handle, WRITE)
        read = struct.pack("=II", handle, 0)
        end = struct.pack("=I", handle)
        with mapping:
            split = size // 2
            start = split - min(16384, split)
            expected_neighbor = bytes([0xA7]) * 128
            fcntl.ioctl(fd, CPU_PREP, write)
            mapping[split : split + 128] = expected_neighbor
            fcntl.ioctl(fd, CPU_FINI, end)
            for turn in range(32):
                fcntl.ioctl(fd, CPU_PREP, write)
                if sparse:
                    # Allocate lines on read and dirty just one byte in each.
                    # Streaming full-line stores may bypass the cache.
                    data = bytearray(mapping[start:split])
                    for j in range(13, len(data), 64):
                        data[j] ^= 0x55
                        mapping[start + j] = data[j]
                else:
                    data = bytes([turn + 1]) * (split - start)
                    mapping[start:split] = data
                if finish:
                    fcntl.ioctl(fd, CPU_FINI, end)
                then = time.monotonic_ns()
                fcntl.ioctl(fd, CPU_PREP, read)
                latencies.append(time.monotonic_ns() - then)
                if mapping[split : split + 128] != expected_neighbor:
                    raise RuntimeError("Neighbour changed")
                value = mapping[start:split]
                fcntl.ioctl(fd, CPU_FINI, end)
                if value != data:
                    failed += 1
                    lost += sum(a != b for a, b in zip(value, data, strict=True))
    print(
        "wc" if domain & COHERENT else "cached",
        size,
        "sparse" if sparse else "full",
        "paired" if finish else "pending",
        f"failed={failed}/32 bytes={lost} median_prep_us={statistics.median(latencies) / 1000:.1f}",
    )
    return failed


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("Run as a render user")
    errors = 0
    for size in (4096, 65536, 1048576):
        for domain in (GART, GART | COHERENT):
            for finish in (True, False):
                for sparse in (True, False):
                    errors += check(domain, size, finish, sparse)
    raise SystemExit(int(errors != 0))
