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
