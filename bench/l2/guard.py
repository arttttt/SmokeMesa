#!/usr/bin/env python3
"""Run a short GPU workload under the tablet's existing frequency policy."""

import subprocess
import sys
import time
from pathlib import Path

MIN_VOLTAGE_UV = 3_520_000

gpu = Path("/sys/class/devfreq/57000000.gpu")
power = Path("/sys/class/power_supply/bq27520g4-0")
sensors = list(Path("/sys/class/thermal").glob("thermal_zone*/temp"))


def read(path):
    return int(path.read_text())


def sample():
    return max(map(read, sensors)), read(power / "voltage_now")


if len(sys.argv) < 2:
    raise SystemExit("usage: guard.py COMMAND [ARG ...]")
if read(gpu / "max_freq") > 708000000 or read(gpu / "min_freq") != 72000000:
    raise SystemExit("Check GPU limits before testing (72–708 MHz)")
if (gpu / "governor").read_text().strip() != "simple_ondemand":
    raise SystemExit("Expected simple_ondemand")
peak, low = sample()
if low < MIN_VOLTAGE_UV or peak >= 65000:
    raise SystemExit(f"Let the tablet cool or charge first ({peak} m°C, {low} µV)")
start = time.monotonic()
with subprocess.Popen(sys.argv[1:]) as child:
    try:
        while child.poll() is None:
            temp, voltage = sample()
            peak, low = max(peak, temp), min(low, voltage)
            if peak >= 83000 or low < MIN_VOLTAGE_UV or time.monotonic() - start > 60:
                raise SystemExit("Discard incomplete run")
            time.sleep(0.1)
    finally:
        if child.poll() is None:
            child.kill()
        print(f"peak={peak} m°C, minimum={low} µV", file=sys.stderr)
    sys.exit(child.returncode)
