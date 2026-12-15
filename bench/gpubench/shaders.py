#!/usr/bin/env python3
"""Generate a private header for the matching GpuBench-mocha.apk."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

APK_SHA256 = "4ec8a723d9337b60edfcfd1ac6478774ae0dbd4e43ae9226c1156e52f4d6e03c"
SOURCES = {
    "vertex": b"attribute vec2 p;",
    "blend": b"precision mediump float; uniform vec4 c;",
    "maths": b"precision highp float; varying vec2 uv;",
    "sample4": b"precision mediump float; varying vec2 uv; uniform sampler2D s;",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.apk.read_bytes()).hexdigest() != APK_SHA256:
        parser.error("unrecognized APK, check the workload before comparing results")
    with ZipFile(args.apk) as archive:
        dex = archive.read("classes.dex")
    for name, prefix in SOURCES.items():
        matches = re.findall(rb"(" + re.escape(prefix) + rb"[ -~]+)\x00", dex)
        if len(matches) != 1 or b"void main()" not in matches[0]:
            parser.error(f"missing or ambiguous {name} shader")
        literal = json.dumps(matches[0].decode("ascii"))
        print(f"static const char {name}[] = {literal};")


if __name__ == "__main__":
    main()
