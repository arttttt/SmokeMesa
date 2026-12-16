# SmokeMesa

ARMv7 Mesa builds for Tegra graphics. The numbered branch is a clean
upstream release. This branch carries the ordered patches and build tools.

| Ref | Purpose |
| --- | --- |
| `26.3` | Unmodified upstream `mesa-26.3.2` at `959338a325b2` |
| `patches` | [Series](series), [base commit](mesa.lock) and build scripts |
| `upstream` | [Mesa](https://gitlab.freedesktop.org/mesa/mesa) |

## Prepare

Run on the `patches` branch. The selected recipe is a **commit**.
Commit draft changes locally before trying them with this wrapper.

```sh
git fetch upstream tag mesa-26.3.2
./build.sh --check
./build.sh --prepare
```

The check loads the base into a temporary Git index and applies the
series in order. It prints the resulting tree ID without committing
anything to either branch. Preparation writes disposable sources under
`.smoke/<recipe>/<base>/src` and refreshes that directory on each run.
Keep edits in the patch queue. Run `./build.sh` for the interactive menu.
With no arguments outside a terminal it checks the queue.

Each directory under [patches/](patches/) groups a related series.
The root [series](series) file lists patches in application order, with
blank lines between groups. Numbers are stable identifiers and may have
gaps. The builder never sorts or scans directories.

Use a number above the highest one in the repository. Add the path after its
dependencies in the appropriate block of `series`. Start a new directory
and block for a new topic. Commit both the patch and the list before
running `./build.sh --check`.

## Build for Debian armhf

Use a Linux build host with Git, Bash, rsync, tar, Clang, LLD, LLVM tools,
pkg-config, Ninja, Meson, Python and Mako. Set `ARM_SYSROOT` to an absolute
Debian armhf development sysroot with libc, C++ runtime, zlib, expat,
libdrm, libelf and libudev development files. The desktop profile also
requires libglvnd-core-dev, libwayland-dev, libwayland-egl-backend-dev,
libffi-dev, wayland-protocols ≥ 1.49 and a **host** wayland-scanner
matching the sysroot's Wayland version. Keep host and target tools separate.

```sh
export ARM_SYSROOT="$HOME/DATA/projects/SmokeMesa/.smoke/armhf-deb"
./build.sh --build --debian
# Use the directory printed on the last line.
export SMOKE_MESA_DEBS=$(./scripts/pack-debian.sh /path/to/debian.XXXXXXXX)
```

The Debian profile also needs X11, X11-XCB, Xext, Xfixes, Xrandr, Xxf86vm,
xshmfence, X11 protocol headers and XCB development files for DRI3, GLX,
Present, RandR, Render, Shape, SHM, Sync and XFixes. It builds Wayland,
GLX, EGL, GBM, Nouveau, Tegra and the softpipe fallback. Packaging uses
Docker and the `debian:bookworm-slim` image. It leaves GLVND in place.

Use the printed package directory as `SMOKE_MESA_DEBS` for
[SmokeMainline](https://github.com/arttttt/SmokeMainline/blob/patches/DEBIAN.md).
On an existing Debian 13 armhf system, copy the directory to the tablet,
stop the graphical session and run these commands from that directory.

```sh
sha256sum --check SHA256SUMS
apt-get --no-remove --no-install-recommends install ./*.deb
```

The five packages install SmokeMesa in Debian's standard multiarch
paths. All compositors and clients use those libraries by default.
`./build.sh --build` still produces a standalone Wayland test directory.

For the minimal boot runtime, point `SMOKE_MAINLINE` at a clean checkout
of [SmokeMainline](https://github.com/arttttt/SmokeMainline) containing
the diagnostic clients. The output also records the client commit.

```sh
export SMOKE_MAINLINE="$HOME/DATA/projects/SmokeMainline"
./build.sh --build --boot
```

## Move forward

1. Fetch the next release tag into the local repository.
2. Run `./build.sh --check --mesa mesa-X.Y.Z`, then build with the same override.
3. Refresh only the patches that need changes. Drop upstreamed fixes. Update
   both fields of `mesa.lock` together in a recipe commit.
4. Fast-forward the numbered branch to the verified upstream tag. For a new
   series create its branch directly from its first selected tag.
5. Record a known working patch commit and its upstream commit. Use
   `./build.sh --build --ref <patch-commit-or-tag>` to replay it.

Release tags and patch milestones are independent. No milestone tag is
required for routine work. Reproduction requires the upstream tag, the
recipe commit and matching build dependencies.

## Graphics checks

The first entry carries [Mesa !45355](https://gitlab.freedesktop.org/mesa/mesa/-/merge_requests/45355).
The next three address coherent GART slab mappings, explicit block-linear
scanout and clipped clears. Patches 0005 and 0006 request coherent mappings
for tiled images and internal NVC0 storage allocated in GART on supported
SoCs. This reduces repeated cache maintenance on command submission.

The desktop build enables GLES 1 for EGL configuration selection. GTK 4.18
omits `EGL_RENDERABLE_TYPE`, whose default requires the ES 1 bit. Without
it, Wayland clients can silently fall back to Cairo. Check the renderer
inside a GTK application as well as in the compositor.

With the [diagnostic client](https://github.com/arttttt/SmokeMainline/blob/patches/scripts/mesa-probe.c),
check `--buffers`, `--scissor` and `--stencil block` against the Tegra DRM
node using the new libraries. The negative control `--stencil linear`
still loses stencil on this GPU. Applications that require depth or stencil
should request a supported block-linear target or render to a tiled
offscreen framebuffer before copying to linear scanout.
