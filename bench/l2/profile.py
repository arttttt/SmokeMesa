#!/usr/bin/env python3
"""Measure Nouveau ioctls and enclosed DMA events in selected armhf processes."""

import argparse
import os
import re
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

# Only the command number is variable in the upper ioctl size/direction bits.
commands = {0x6481: "PUSHBUF", 0x6482: "CPU_PREP", 0x6483: "CPU_FINI"}
events = (
    "raw_syscalls/sys_enter",
    "raw_syscalls/sys_exit",
    "dma/dma_sync_single_for_device",
    "dma/dma_sync_single_for_cpu",
    "dma/dma_sync_sg_for_device",
    "dma/dma_sync_sg_for_cpu",
)
line = re.compile(r"-(\d+)\s+.*?\s(\d+\.\d+): (\w+): (.*)")
ioctl = re.compile(r"NR 54 \([^,]+, ([0-9a-f]+),")


def report(trace, owners):
    calls = defaultdict(list)
    sync = Counter()
    sizes = Counter()
    active = {}
    seen = 0
    for row in trace.splitlines():
        match = line.search(row)
        if not match:
            continue
        tid, stamp, event, data = match.groups()
        who = owners.get(tid)
        if not who:
            continue
        if event == "sys_enter":
            seen += 1
            active.pop(tid, None)
            entry = ioctl.match(data)
            if entry:
                cmd = commands.get(int(entry[1], 16) & 0xFFFF)
                if cmd:
                    active[tid] = (cmd, float(stamp))
        elif event == "sys_exit":
            pair = active.pop(tid, None)
            if pair:
                cmd, start = pair
                calls[who, cmd].append((float(stamp) - start) * 1e6)
        elif event.startswith("dma_sync_"):
            cmd = active[tid][0] if tid in active else "outside"
            device = data.split(" ", 1)[0]
            key = who, cmd, device, event
            sync[key] += 1
            size = re.search(r"\bsize=(\d+)", data)
            if size:
                sizes[key] += int(size[1])
    print("ioctls", seen, "DMA events", sum(sync.values()))
    for key, times in sorted(calls.items()):
        print(
            *key,
            len(times),
            "median/p95/max us",
            *(
                round(n, 1)
                for n in (
                    statistics.median(times),
                    sorted(times)[int(0.95 * len(times))],
                    max(times),
                )
            ),
        )
    for key, count in sorted(sync.items()):
        print(*key, count, "bytes", sizes.get(key, "unknown"))
    if not calls:
        raise SystemExit("No Nouveau ioctls sampled")


def capture(owners, seconds):
    instance = Path("/sys/kernel/tracing/instances") / f"smoke-{os.getpid()}"
    instance.mkdir()

    def write(path, value):
        (instance / path).write_text(value + "\n")

    try:
        write("tracing_on", "0")
        write("trace_clock", "global")
        write("buffer_size_kb", "2048")
        write("set_event_pid", " ".join(owners))
        for event in events:
            if event.startswith("raw_syscalls"):
                # __NR_ioctl on armhf
                write(f"events/{event}/filter", "id == 54")
            write(f"events/{event}/enable", "1")
        write("tracing_on", "1")
        print("Recording", seconds, "seconds", flush=True)
        time.sleep(seconds)
        write("tracing_on", "0")
        for stats in instance.glob("per_cpu/cpu*/stats"):
            if re.search(r"overrun:\s*[1-9]", stats.read_text()):
                raise SystemExit("Trace overflow")
        return (instance / "trace").read_text()
    finally:
        instance.rmdir()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=int, choices=range(1, 31))
    parser.add_argument("pid", nargs="+", type=int)
    args = parser.parse_args()
    owners = {}
    for pid in args.pid:
        proc = Path("/proc") / str(pid)
        for task in (proc / "task").iterdir():
            owners[task.name] = (proc / "comm").read_text().strip()
    report(capture(owners, args.seconds), owners)
