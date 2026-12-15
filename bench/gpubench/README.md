# GpuBench on Linux

This runner reproduces the six offscreen GLES workloads from the Mi Pad
`GpuBench-mocha.apk` benchmark (package `net.psigod.gpubench`). Supply a
local copy of the APK. The shader extractor accepts the build with SHA-256
`4ec8a723d9337b60edfcfd1ac6478774ae0dbd4e43ae9226c1156e52f4d6e03c`.
The shader strings remain outside version control. The executable contains
the shaders, so keep the resulting binary local.

## Build and run

On Linux with Python 3, a C compiler and EGL and GLES development files,
run the following from the root of the repository. For cross builds, use
the target sysroot and linker in place of the host toolchain.

```sh
mkdir -p .smoke/gpubench
python3 bench/gpubench/shaders.py "$HOME/Downloads/GpuBench-mocha.apk" > .smoke/gpubench/shaders.h
cc -std=c11 -O2 -Wall -Wextra -I.smoke/gpubench bench/gpubench/main.c \
   -o .smoke/gpubench/gpubench -lEGL -lGLESv2
```

On the target, choose a render node backed by Nouveau. Run the program
as a user with render access. Record the reported renderer and check
the exit status before accepting any scores.

```sh
set -eu
node=
for dev in /sys/class/drm/renderD*; do
    if [ "$(basename "$(readlink "$dev/device/driver")")" = nouveau ]; then
        node=/dev/dri/${dev##*/}
        break
    fi
done
test -n "$node"
for run in 1 2 3; do
    .smoke/gpubench/gpubench "$node" > "gpubench-$run.txt"
    cat "gpubench-$run.txt"
done
```

## Interpretation

The runner requests an ES 2 context and selects the device through EGL
extensions. It creates a 16 × 16 pbuffer and draws into a 1536 × 2048 RGBA
texture. Each workload warms up for 0.5 seconds and measures at least
4 seconds. Every iteration ends with `glFinish`. The output includes a
monotonic start time in seconds for alignment with temperature and frequency
samples. A final center pixel from the geometry pass checks the readback.

| Metric | Operations per iteration |
| --- | --- |
| Blended fill, Mpix/s | Eight fullscreen draws using source alpha |
| Shader, frames/s | One fullscreen draw with the original 32-step fragment loop |
| Texturing, Mtexel/s | Two fullscreen draws with four bilinear texture fetches per pixel |
| Geometry, Mtri/s | Two draws of a 256 × 512 grid with two triangles per cell |
| Upload, MB/s | One 1024 × 1024 RGBA update consumed by a 64 × 64 draw |
| Readback, MB/s | One full framebuffer read of 12 MiB |

Metrics use decimal millions. These are isolated workload rates. The
readback repeatedly reads the same framebuffer and upload includes a draw.
Neither measures raw DRAM bandwidth. No frames go through the desktop
compositor. Android uses Java GLES bindings and a different EGL platform,
so raw comparisons include those differences. Record the governor, power
source, brightness, cooling time and temperatures alongside the results.

For diagnosis, append one or more names from the output, for example
`alu_fps` or `tex_Mtexel_s geom_Mtri_s`. Selected cases keep their original
order. A readback-only run seeds the framebuffer first. Use the complete
sequence without filters for comparisons against the Android application.
