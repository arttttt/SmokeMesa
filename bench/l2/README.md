# GK20A memory checks

Run as a member of the render group on a Debian armhf Mi Pad with SmokeMesa
and Python 3. Use a normal interpreter with assertions enabled. Keep the GPU
on simple_ondemand with a 72 MHz floor and a 708 MHz ceiling for this run.
The guard checks these settings and monitors voltage and temperature.
It does not write any settings. Discard output if the guard exits nonzero.

```sh
cd bench/l2
set -e
for test in mesh updates prime export; do
    python3 guard.py python3 -u check.py "$test"
done
```

- `mesh` checks every pixel in four frames after repeated 6 MiB vertex uploads.
- `updates` tests vertex and index buffers at and above the 2 MiB threshold,
  including GPU copies, CPU mapping, partial flushes and orphaning.
- `prime` alternates two contexts and compares six frames with the first CPU
  reads from a linear Tegra dma-buf after fence completion. Compare the
  printed hashes across builds. At the reduced TTM limit, repeat with
  `prime-reclaim` to retain the same Tegra dma-buf across six rounds of
  reclaim. Its timing includes the other process, so compare hashes only.
- `export` writes to an ordinary texture before exporting it via EGL. It
  imports that dma-buf and verifies reads and writes in both directions.
  `busy-export` queues another 48 blended layers and requires a pending
  fence immediately before creating the EGLImage. Check the PRIME ioctl
  in the trace to distinguish a kernel wait from waiting inside EGL.

## Pressure and kernel counters

Boot the temporary SmokeMainline image with `patches/optional/l2-stats.patch` appended to its series. Stop the
desktop. With 4 KiB pages the following root shell temporarily lowers the
system-wide TTM page limit to 128 MiB. The render user must have read
access to these scripts. The workload keeps 192 MiB of unique colors live.

```sh
(
    set -eu
    test "$(getconf PAGESIZE)" = 4096
    stats=/sys/module/nouveau/parameters/l2_stats
    limit=/sys/module/ttm/parameters/pages_limit
    old=$(cat "$limit")
    cat "$stats"
    trap 'echo "$old" >"$limit"' EXIT
    echo 32768 >"$limit"
    runuser -u smoke -- python3 guard.py python3 -u check.py pressure
    cat "$stats"
)
```

Require increases in both `moves` and `restores` during pressure with no
handoffs. Check `reused_pages` across successive cases and `handoff`
around late export. Passing a pixel check alone does not establish eviction.

Repeat the pressure command with `concurrent` to allocate 168 MiB in a
second process during a GPU draw. Require an unsignalled GL fence after
the first allocation, an intact CPU mapping and two correct frames.
The GL fence alone cannot identify the object selected for eviction.

Run `shared` at the regular limit and `shared-reclaim` at 128 MiB. A second process imports a linear Nouveau BO
via PRIME and uses CPU_PREP/FINI on its own handle. The GPU and CPU take
turns changing opposite halves. Compare both after every handoff. A busy
NOWAIT request is retried in blocking mode before touching the mapping.

The latter adds a third process that allocates 168 MiB after the second
CPU write, while the owner, EGL and CPU client keep their handles open.
Check kernel counters or a diagnostic trace to confirm actual movement.

## Adjacent CPU suballocations

Run `python3 guard.py python3 -u cpu_prep.py` on the same render node.
The paired case finishes the write before reading. The pending case
models two consecutive CPU accesses without an intervening submission or
CPU_FINI. The kernel sees a whole-object CPU_PREP for the second access.
No GPU writes are submitted. Both suballocations must keep their contents.
The printed times include Python ioctl overhead.

## Measure the real submission path

As root on armhf, run
`python3 profile.py 8 $(pgrep -x gnome-shell) $(pgrep -x gnome-control-c)`
and scroll the Settings sidebar. The script creates an isolated tracefs
instance for the existing threads, then removes it. No raw trace is saved.
Durations are wall times, including waits and tracing overhead. DMA events
are counted inside the calling thread's ioctl interval. An empty count
does not exclude work by other threads or in GPU firmware.

Repeat the pressure procedure with `attachments` on a regular kernel
(omit both reads of the optional stats file). One DRM client keeps mapped
linear GART allocations, both cached and write-combined, without an L2 hint.
A second uses 208 MiB of color and depth/stencil renderbuffers with GL
fences. Every resolved pixel must match its expected quadrant and frame.
Run once with the normal limit first to isolate rendering errors. The
printed kind pairs are separate GEM_NEW probes of the kernel's layout
selection. They do not sample the private GL handles. Minor faults indicate
mapping activity, not the exact number of GPU pages evicted.

### PRIME across suspend

Run `python3 guard.py python3 -u check.py prime-resume` as the render user.
Once `ready-for-suspend` appears, trigger a short scheduled sleep from a
separate privileged session with a verified wake source. The client never
requests sleep. The second render of scene 0 stays resident with its PRIME
copy until the kernel's successful suspend count increases.
Compare the CPU mapping and GL readback against the pre-sleep hash, then
render two more frames. Time spent waiting for suspend is excluded.

### Composition

Run `python3 guard.py python3 -u check.py compose` without a compositor.
Each row reports pass, source, scissor divisor on both axes, mode,
Mpixel/s, final GPU MHz and monotonic start/end in ns. Replacement and
opaque use the same shader and alpha 1. Only GL_BLEND differs. Alpha 0.5
checks a destination-dependent case. The first draw and the untouched
corner are checked outside timing. Work per sample is constant in pixels.
This measures GLES drawing and synchronization, not desktop frame rate.

### Uploads

Run `python3 guard.py python3 -u check.py uploads` on the same GPU.
The first three columns are channels, patch width and row stride in bytes.
The four medians in microseconds cover a CPU copy, TexSubImage2D, a
completion wait, then the first textured draw including its wait. These
are synchronous stage timings. Each case checks all 512 × 512 pixels after
each of 15 updates, including padding, untouched areas and old contents.

### GTK 4

In the unprivileged Wayland session run `python3 guard.py python3 -u gtk_upload.py`.
This requires a GL renderer. Each line contains a GdkMemoryFormat (2 for
RGBA, 0 for BGRA, 7 for RGB), texture width, row padding in bytes, reuse
mode and median milliseconds for submission, download and the combined
operation. The 128 case replaces a separate layer on a cached background.
Every 512 × 512 downloaded frame is compared with the expected BGRA bytes.
Totals include synchronization and readback. They are not frame times.

Use `check.py staging` under the same guard to compare 16 equal-sized
updates with explicit waits, alternating heights and asynchronous updates.
The monotonic interval in ns excludes the final full-frame validation.
Correlate it with Nouveau GEM_NEW counts for the render process. Timings
alone cannot show reuse. No intermediate readback displaces the upload BO.
