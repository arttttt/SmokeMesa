# GNOME Settings sidebar

Open the Settings overview with the left list at 200% on the 1536 × 2048
DSI-1 monitor. Use the same panel and window size across runs. Ensure the
desktop account (default `smoke`, override with `SMOKE_USER`) has Python GI,
AT-SPI, display access and access to the script. Limit GPU to 708 MHz.

Run `python3 sidebar.py 6` as root. The helper sends local virtual touch
events through Mutter in the desktop user's session. It resets the scroll
position before each swipe and rejects trials with little displacement or
a late release. It never sets a governor or a clock limit.

The root process measures intervals between DRM deliveries on CRTC 0
starting 50–450 ms after touch down. A slow interval exceeds 25 ms.
Frequencies are time-weighted averages of requested transitions over
the first 200 ms. A zero transition count means only the initial frequency
was available. Battery current is a single sample after a swipe. This is
neither an energy measurement nor proof that pixels appeared on the panel.

When the diagnostic kernel exposes nouveau_gart/nouveau_l2_drain, the
same run also reports total calls, frees and moves in accepted intervals,
and cumulative drain time overlapping normal and long intervals. This
is a sum of per-call elapsed times across all threads. It can include
off-path work or lock waits and does not establish a causal delay.

## Wayland buffer reuse

`wayland-age.c` uses a small GLES2 window. It checks every retained pixel
against the frame that EGL reports, repaints only the bands changed since
that frame and checks the result before each swap. Two resizes exercise
invalidation. The printed rows are buffer ages, one row per window size.
An age of zero is valid for a new buffer. A run with no reuse cannot verify
preservation and fails the check. Run as the desktop user.

```sh
protocol=$(pkg-config --variable=pkgdatadir wayland-protocols)/stable/xdg-shell/xdg-shell.xml
out=$(mktemp -d)
wayland-scanner client-header "$protocol" "$out/xdg-shell-client-protocol.h"
wayland-scanner private-code "$protocol" "$out/xdg-shell.c"
cc -O2 -I"$out" wayland-age.c "$out/xdg-shell.c" -o "$out/wayland-age" \
    $(pkg-config --cflags --libs wayland-client wayland-egl egl glesv2)
"$out/wayland-age"
```

## First-use GSK shader compilation

Capture the programs in a separate run of the GTK application with
`MESA_SHADER_CAPTURE_PATH` set to a new directory. Select the programs
created during the swipe. The numeric filenames depend on earlier draws.
Keep captures local. Supply each file in its original link order.

Run as the desktop user under Wayland. The client uses Python 3, EGL and
GLES 3.2. It handles GSK programs with one vertex shader, one fragment
shader and numbered `IN` attributes. This example uses three captures.

```sh
cache=$(mktemp -d)
for run in cold warm; do
    MESA_SHADER_CACHE_DIR="$cache" python3 gtk-shaders.py \
        15.shader_test 16.shader_test 17.shader_test >"$run.jsonl"
done
```

Use a fresh cache for every pair and build. Check the renderer in the first
record. Timing pairs are elapsed and calling-thread CPU milliseconds.
`compile_ms` spans vertex compilation through link status. `draw` includes
binding a dummy texture, program setup and completion of an offscreen draw.
`bounds_ns` contains monotonic timestamps at the start and after each of
the four stages. Peak RSS covers the process so far. The first program can
include one-time compiler setup. Check actual presentation separately with
the Settings swipe and verify rendered pixels with `../l2/gtk_upload.py`.
