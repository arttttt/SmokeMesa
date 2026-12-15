#!/usr/bin/env python3
"""Measure page-flip delivery during repeated swipes in GNOME Settings on Mi Pad."""

import itertools
import json
import os
import pwd
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

cpu = Path("/sys/devices/system/cpu/cpufreq/policy0")
gpu = Path("/sys/class/devfreq/57000000.gpu")
battery = Path("/sys/class/power_supply/bq27520g4-0")


def read(path):
    return int(path.read_text())


def swipe(count):
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi, Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def call(dest, path, iface, method, sig=None, *args, conn=bus):
        params = GLib.Variant(sig, args) if sig else None
        return conn.call_sync(
            dest, path, iface, method, params, None, 0, 5000, None
        ).unpack()

    # libatspi connects directly to peers even during desktop discovery.
    # Stay on the shared accessibility bus so older atk-bridge instances
    # do not retain pidfds for each invocation of this benchmark.
    (address,) = call("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress")
    flags = Gio.DBusConnectionFlags
    a11y = Gio.DBusConnection.new_for_address_sync(
        address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None
    )

    def owner_pid(conn, name):
        return call(
            "org.freedesktop.DBus", "/org/freedesktop/DBus",
            "org.freedesktop.DBus", "GetConnectionUnixProcessID", "(s)", name,
            conn=conn,
        )[0]

    accessible = "org.a11y.atspi.Accessible"
    (apps,) = call(
        "org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root",
        accessible, "GetChildren", conn=a11y,
    )
    pid = owner_pid(bus, "org.gnome.Settings")
    app, root = next(entry for entry in apps if owner_pid(a11y, entry[0]) == pid)

    def query(path, iface, method, *args):
        return call(app, path, iface, method, *args, conn=a11y)

    def sidebar(path, depth=0):
        (role,) = query(path, accessible, "GetRole")
        if role == Atspi.Role.SCROLL_BAR:
            (area,) = query(
                path, "org.a11y.atspi.Component", "GetExtents",
                "(u)", int(Atspi.CoordType.WINDOW),
            )
            if area[0] < 200 and area[3] > 400:
                yield path
        if depth < 15:
            (children,) = query(path, accessible, "GetChildren")
            if len(children) < 15:
                for name, child in children:
                    if name == app:
                        yield from sidebar(child, depth + 1)

    bar = next(sidebar(root))
    props = "org.freedesktop.DBus.Properties"
    value = ("org.a11y.atspi.Value", "CurrentValue")

    def position():
        return query(bar, props, "Get", "(ss)", *value)[0]

    rd = "org.gnome.Mutter.RemoteDesktop"
    sc = "org.gnome.Mutter.ScreenCast"
    (path,) = call(rd, "/org/gnome/Mutter/RemoteDesktop", rd, "CreateSession")

    def touch(method, *args):
        return call(rd, path, rd + ".Session", method, *args)

    try:
        (session_id,) = call(
            rd,
            path,
            "org.freedesktop.DBus.Properties",
            "Get",
            "(ss)",
            rd + ".Session",
            "SessionId",
        )
        (cast,) = call(
            sc,
            "/org/gnome/Mutter/ScreenCast",
            sc,
            "CreateSession",
            "(a{sv})",
            {"remote-desktop-session-id": GLib.Variant("s", session_id)},
        )
        (stream,) = call(
            sc, cast, sc + ".Session", "RecordMonitor", "(sa{sv})", "DSI-1", {}
        )
        touch("Start")
        time.sleep(0.45)
        for turn in range(count):
            if (
                read(gpu / "max_freq") > 708000000
                or read(battery / "voltage_now") < 3650000
            ):
                raise RuntimeError("Check power and GPU limit")
            temps = [
                read(f) for f in Path("/sys/class/thermal").glob("thermal_zone*/temp")
            ]
            if max(temps) > 78000:
                raise RuntimeError("Cooling required")
            # Kinetic scrolling may still update the adjustment after an
            # AT-SPI reset. Require a settled origin before injecting a swipe.
            for _ in range(4):
                query(bar, props, "Set", "(ssv)", *value, GLib.Variant("d", 0.0))
                time.sleep(0.6)
                if abs(position()) <= 1:
                    time.sleep(0.5)
                    if abs(position()) <= 1:
                        break
            else:
                raise RuntimeError("Sidebar did not return to top")
            start = time.monotonic()
            touch("NotifyTouchDown", "(sudd)", stream, 0, 96.0, 620.0)
            for step in range(1, 31):
                time.sleep(max(0, start + step * 0.012 - time.monotonic()))
                touch(
                    "NotifyTouchMotion", "(sudd)", stream, 0, 96.0, 620.0 - step * 8.5
                )
            touch("NotifyTouchUp", "(u)", 0)
            duration = time.monotonic() - start
            time.sleep(1.25)
            result = {
                "run": turn + 1,
                "t": start,
                "duration": round(duration * 1000),
                "distance": round(position(), 1),
                "temp": max(temps) / 1000,
                "ma": read(battery / "current_now") // 1000,
            }
            print(json.dumps(result), flush=True)
    finally:
        touch("Stop")


def sample(count):
    user = pwd.getpwnam(os.environ.get("SMOKE_USER", "smoke"))
    runtime = f"/run/user/{user.pw_uid}"
    env = {
        "HOME": user.pw_dir,
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
        "WAYLAND_DISPLAY": "wayland-0",
        "XDG_CURRENT_DESKTOP": "GNOME",
        "XDG_SESSION_TYPE": "wayland",
        "PATH": "/usr/bin:/bin",
    }
    trace = Path("/sys/kernel/tracing/instances") / f"sidebar-{os.getpid()}"
    trace.mkdir()

    def write(path, value):
        (trace / path).write_text(value + "\n")

    try:
        write("tracing_on", "0")
        write("trace_clock", "mono")
        write("buffer_size_kb", "1024")
        for event in (
            "drm/drm_vblank_event_delivered",
            "power/cpu_frequency",
            "devfreq/devfreq_frequency",
        ):
            write(f"events/{event}/enable", "1")
        l2 = "events/nouveau_gart/nouveau_l2_drain/enable"
        tracing_l2 = (trace / l2).exists()
        if tracing_l2:
            write(l2, "1")
        write("tracing_on", "1")
        initial = read(cpu / "scaling_cur_freq")
        initial_gpu = read(gpu / "cur_freq")
        result = subprocess.run(
            [sys.executable, __file__, str(count)],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
            user=user.pw_uid,
            group=user.pw_gid,
            extra_groups=os.getgrouplist(user.pw_name, user.pw_gid),
            check=True,
            timeout=10 + count * 8,
        )
        write("tracing_on", "0")
        for stats in trace.glob("per_cpu/cpu*/stats"):
            if re.search(r"overrun:\s*[1-9]", stats.read_text()):
                raise RuntimeError("Trace overflow")
        lines = (trace / "trace").read_text().splitlines()
    finally:
        trace.rmdir()
    flips = {}
    drains = []
    freqs = [(0, initial)]
    gpu_freqs = [(0, initial_gpu)]
    for row in lines:
        match = re.search(r"(\d+\.\d+): (\w+): (.*)", row)
        if not match:
            continue
        t, event, data = match.groups()
        if event == "drm_vblank_event_delivered":
            seq = re.search(r"crtc=0, seq=(\d+)", data)
            if seq:
                flips.setdefault(int(seq[1]), float(t))
        elif event == "nouveau_l2_drain":
            values = dict(re.findall(r"(\w+)=(-?\d+)", data))
            if int(values["ret"]):
                raise RuntimeError("L2 drain failed")
            end = float(t)
            drains.append(
                (
                    end - int(values["ns"]) * 1e-9,
                    end,
                    int(values["move"]),
                    int(values["policy"]),
                )
            )
        elif event == "cpu_frequency" and "cpu_id=0" in data:
            freqs.append((float(t), int(re.search(r"state=(\d+)", data)[1])))
        elif event == "devfreq_frequency" and "57000000.gpu" in data:
            gpu_freqs.append((float(t), int(re.search(r"freq=(\d+)", data)[1])))

    def avg(points, lo, hi):
        now = points[0][1]
        total = 0.0
        for when, value in points:
            if when >= hi:
                break
            if when > lo:
                total += (when - lo) * now
                lo = when
            now = value
        return total + (hi - lo) * now

    policy = (cpu / "scaling_governor").read_text().strip()
    print(
        "policy",
        policy,
        "CPU transitions",
        len(freqs) - 1,
        "GPU transitions",
        len(gpu_freqs) - 1,
    )
    if not flips:
        raise RuntimeError("No DRM delivery events")
    all_gaps = []
    bins = {False: [], True: []}
    by_path = [0, 0]
    policies = [0, 0, 0]
    for row in result.stdout.splitlines():
        item = json.loads(row)
        start = item.pop("t")
        events = sorted(
            (t - start) * 1000 for t in flips.values() if 0 < t - start < 0.6
        )
        gaps = [(a, b - a) for a, b in itertools.pairwise(events) if 50 <= a < 450]
        if item["distance"] < 120 or not gaps or not 320 <= item["duration"] <= 420:
            print("invalid", json.dumps(item))
            continue
        all_gaps.extend(b for a, b in gaps)
        if tracing_l2:
            # Attribute only time inside consecutive flip intervals.
            # Sum per-call overlap; overlapping CPUs may contribute twice.
            item["first_l2_us"] = round(
                sum(
                    max(0, min(start + events[0] / 1000, end) - max(start, begin))
                    for begin, end, _, _ in drains
                )
                * 1e6,
                1,
            )
            for a, b in gaps:
                lo, hi = start + a / 1000, start + (a + b) / 1000
                total = 0.0
                for begin, end, move, kind in drains:
                    if lo <= end < hi:
                        by_path[move] += 1
                        policies[kind] += 1
                    total += max(0, min(hi, end) - max(lo, begin))
                bins[b > 25].append(total * 1e6)
        item.update(
            first=round(events[0], 1),
            intervals=len(gaps),
            slow=sum(b > 25 for a, b in gaps),
            early=sum(b > 25 and a < 250 for a, b in gaps),
            worst=round(max(b for a, b in gaps), 1),
            cpu_mhz=round(avg(freqs, start, start + 0.2) / 200),
            gpu_mhz=round(avg(gpu_freqs, start, start + 0.2) / 200000),
        )
        print(json.dumps(item))
    if tracing_l2:
        print("L2 all/window_free/window_move", len(drains), *by_path)
        print("L2 ordinary/image/static", *policies)
        for slow, times in bins.items():
            if times:
                print(
                    "L2 slow" if slow else "L2 normal",
                    "gaps/hit/sum_us/max_us",
                    len(times),
                    sum(t > 0 for t in times),
                    round(sum(times), 1),
                    round(max(times), 1),
                )
    if not all_gaps:
        raise RuntimeError("No valid swipe")
    print(
        "slow/total",
        sum(t > 25 for t in all_gaps),
        len(all_gaps),
        "median/p95 ms",
        round(statistics.median(all_gaps), 1),
        round(sorted(all_gaps)[int(0.95 * len(all_gaps))], 1),
    )


if __name__ == "__main__":
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    if not 1 <= runs <= 12:
        raise SystemExit("Expected 1 to 12 swipes")
    if os.geteuid():
        swipe(runs)
    else:
        sample(runs)
