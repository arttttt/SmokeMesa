"""Independent Nouveau process for check.py. All waits are ordered by pipes."""

import errno
import fcntl
import mmap
import os
import struct
import sys
import time
from resource import RUSAGE_SELF, getrusage

import cpu_prep as gem


def pressure(client, size):
    # Keep a mapping with known contents alive throughout reclaim. Its first
    # access after swap may fault before userspace can issue another PREP.
    handle, mapping = gem.allocate(client, gem.GART, 4 << 20)
    end = struct.pack("=I", handle)
    pattern = bytes(range(256)) * (1 << 14)
    fcntl.ioctl(client, gem.CPU_PREP, struct.pack("=II", handle, gem.WRITE))
    mapping[:] = pattern
    fcntl.ioctl(client, gem.CPU_FINI, end)
    print("ready", os.getpid(), flush=True)
    assert input() == "go"
    start = time.monotonic_ns()
    # Do not keep CPU mappings of the pressure objects. GEM holds their refs.
    for index in range(14):
        req = gem.LAYOUT.pack(0, gem.GART | gem.COHERENT, size, 0, 0, 0, 0, 0, 4096)
        assert gem.LAYOUT.unpack(fcntl.ioctl(client, gem.GEM_NEW, req))[0]
        if index == 0:
            print("allocated", start, time.monotonic_ns(), flush=True)
    count = getrusage(RUSAGE_SELF).ru_minflt
    for pos in range(0, len(pattern), 4096):
        assert mapping[pos] == pattern[pos]
    faults = getrusage(RUSAGE_SELF).ru_minflt - count
    fcntl.ioctl(client, gem.CPU_PREP, struct.pack("=II", handle, 0))
    assert mapping[:] == pattern
    fcntl.ioctl(client, gem.CPU_FINI, end)
    print("resident", time.monotonic_ns(), "faults", faults, flush=True)
    assert input() == "done"
    mapping.close()


def exchange(client, fd, size):
    # PRIME_FD_TO_HANDLE and NOUVEAU_GEM_INFO use this process's DRM file.
    raw = fcntl.ioctl(client, 0xC00C642E, struct.pack("IIi", 0, 0, fd))
    handle = struct.unpack("IIi", raw)[0]
    info = struct.Struct("=IIQQQII")
    request = info.pack(handle, 0, 0, 0, 0, 0, 0)

    def query():
        return info.unpack(fcntl.ioctl(client, 0xC0286484, request))

    original = query()
    assert original[2] == size and original[4]
    with mmap.mmap(client.fileno(), size, offset=original[4]) as data:
        print("ready", os.getpid(), flush=True)
        for line in sys.stdin:
            red, blue = map(int, line.split())
            prep = struct.pack("=II", handle, gem.WRITE)
            status = "ready"
            try:
                fcntl.ioctl(
                    client, gem.CPU_PREP, struct.pack("=II", handle, gem.WRITE | 1)
                )
            except OSError as exc:
                if exc.errno != errno.EBUSY:
                    raise
                status = "busy"
                fcntl.ioctl(client, gem.CPU_PREP, prep)
            try:
                split = size // 2
                assert data[:split] == bytes((0, 0, blue, 255)) * (split // 4), (
                    "CPU half"
                )
                assert data[split:] == bytes((red, 0, 0, 255)) * (split // 4), (
                    "GPU half"
                )
                data[:split] = bytes((0, 0, blue + 1, 255)) * (split // 4)
            finally:
                fcntl.ioctl(client, gem.CPU_FINI, struct.pack("=I", handle))
            assert original[3:5] == query()[3:5], "mapping changed"
            print("checked", status, flush=True)


if __name__ == "__main__":
    if not __debug__ or os.geteuid() == 0:
        raise SystemExit("Use check.py as a render user")
    with open(gem.render_node(), "r+b", buffering=0) as client:
        size, fd = map(int, sys.argv[1:])
        if fd < 0:
            pressure(client, size)
        else:
            exchange(client, fd, size)
