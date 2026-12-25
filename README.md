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
A successful `--build` removes the directories of other recipes.
Keep edits in the patch queue. Run `./build.sh` for the interactive menu.
With no arguments outside a terminal it checks the queue.

Keep each feature in its own directory under [patches/](patches/).
Each series starts at `0001`. To add a patch, increment the highest number
in that directory only. Keep the numbers of existing patches when a gap
opens. Refer to a patch by its full path or by series and local number,
for example `tegra-clear/0001`.

The root [series](series) file sets the application order across features.
List each path after its dependencies and separate feature blocks with a
blank line. The builder reads the file in order without sorting the names.
For a new feature, add a directory and a corresponding block. Commit the
patches and `series` together.

Run `./build.sh --check` on the committed revision.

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

The [Tegra clear series](patches/tegra-clear/) includes
[Mesa !45355](https://gitlab.freedesktop.org/mesa/mesa/-/merge_requests/45355)
and forwards clipped clears. [KMS modifier negotiation](patches/tegra-modifiers/)
covers block-linear scanout. The [GART coherency series](patches/gart-coherency/)
requests coherent mappings for slabs, tiled images, internal NVC0 storage
and command buffers on supported SoCs.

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
