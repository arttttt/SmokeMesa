#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
work=$1
profile=$2
version=${3#mesa-}
sysroot=$(realpath "${ARM_SYSROOT:?Set ARM_SYSROOT to a Debian armhf development sysroot}")
src=src
cd "$work"
cat > armhf.ini <<EOF
[binaries]
c = ['clang', '--target=arm-linux-gnueabihf', '--sysroot=$sysroot', '--gcc-toolchain=$sysroot/usr']
cpp = ['clang++', '--target=arm-linux-gnueabihf', '--sysroot=$sysroot', '--gcc-toolchain=$sysroot/usr']
c_ld = 'lld'
cpp_ld = 'lld'
ar = 'llvm-ar'
strip = 'llvm-strip'
pkg-config = 'pkg-config'
[properties]
sys_root = '$sysroot'
pkg_config_libdir = ['$sysroot/usr/lib/arm-linux-gnueabihf/pkgconfig', '$sysroot/usr/share/pkgconfig']
[host_machine]
system = 'linux'
cpu_family = 'arm'
cpu = 'cortex-a15'
endian = 'little'
[built-in options]
# Keep the checkout path out of DWARF. Nouveau keys its shader cache on the ELF build ID.
c_args = ['-mcpu=cortex-a15', '-mfloat-abi=hard', '-fdebug-compilation-dir=.']
cpp_args = ['-mcpu=cortex-a15', '-mfloat-abi=hard', '-fdebug-compilation-dir=.']
EOF
build=build
stage=stage
platform=
glvnd=disabled
gles1=disabled
libdir=lib
glx=disabled
native=surfaceless
drivers=nouveau,tegra
if [[ $profile != boot ]]; then
    build=build-$profile
    stage=stage-$profile
    platform=wayland
    glvnd=enabled
    # GTK 4.18 omits EGL_RENDERABLE_TYPE. Its EGL default requires the ES 1 bit.
    gles1=enabled
fi
if [[ $profile == debian ]]; then
    platform=x11,wayland
    native=auto
    glx=dri
    libdir=lib/arm-linux-gnueabihf
    drivers+=,softpipe
    stage=$(mktemp -d "$work"/debian.XXXXXXXX)
fi
meson setup --reconfigure "$build" "$src" --cross-file armhf.ini --prefix=/usr --libdir="$libdir" \
    --buildtype=minsize --strip --wrap-mode=nofallback -Db_ndebug=true \
    -Dplatforms="$platform" -Degl-native-platform="$native" -Dglx="$glx" -Dglvnd="$glvnd" \
    -Degl=enabled -Dgbm=enabled -Dgles2=enabled -Dgles1="$gles1" \
    -Dgallium-drivers="$drivers" -Dvulkan-drivers= -Dllvm=disabled \
    -Dgallium-va=disabled -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dzstd=disabled -Dshared-glapi=enabled
ninja -C "$build" -j "${JOBS:-6}"
if [[ $profile == debian ]]; then
    DESTDIR="$stage" meson install -C "$build" --no-rebuild
    cp revision "$stage/"
    cp -a "$src/licenses" "$src/docs/license.rst" "$stage/"
    echo "Debian Mesa: $stage"
    exit 0
fi
DESTDIR="$work/$stage" meson install -C "$build" --no-rebuild
if [[ $glvnd == enabled ]]; then
    out=$(mktemp -d "$work"/desktop.XXXXXXXX)
    mkdir "$out/gbm"
    cp -L "$stage"/usr/lib/{libgbm.so.1,libEGL_mesa.so.0,libgallium-$version.so} "$out/"
    cp -L "$stage/usr/lib/gbm/dri_gbm.so" "$out/gbm/"
    cp "$stage/usr/share/glvnd/egl_vendor.d/50_mesa.json" "$out/"
    cp revision "$out/"
    (cd "$out"; sha256sum ./*.so* gbm/*.so 50_mesa.json revision > SHA256SUMS)
    echo "Desktop Mesa: $out"
    exit 0
fi
mainline=$(realpath "${SMOKE_MAINLINE:?Set SMOKE_MAINLINE to the SmokeMainline patches checkout}")
git -C "$mainline" diff --quiet HEAD -- scripts/mesa-probe.c scripts/mesa-show.c
git -C "$mainline" rev-parse HEAD > probe-revision
clang --target=arm-linux-gnueabihf --sysroot="$sysroot" --gcc-toolchain="$sysroot/usr" \
    -mcpu=cortex-a15 -mfloat-abi=hard -fuse-ld=lld -Os -Wall -Werror -s \
    -Istage/usr/include -Lstage/usr/lib -Wl,-rpath-link,"$work/stage/usr/lib" \
    -I"$sysroot/usr/include/libdrm" "$mainline/scripts/mesa-probe.c" \
    "$mainline/scripts/mesa-show.c" -lEGL -lGLESv2 -lgbm -ldrm -lm -o stage/probe
mkdir -p runtime
cp -L stage/probe stage/usr/lib/{libgbm.so.1,libEGL.so.1,libGLESv2.so.2,libgallium-$version.so,gbm/dri_gbm.so} runtime/
for lib in ld-linux-armhf.so.3 libc.so.6 libm.so.6 libdrm.so.2 libexpat.so.1 libz.so.1 libgcc_s.so.1 libstdc++.so.6; do
    cp -L "$sysroot/usr/lib/arm-linux-gnueabihf/$lib" runtime/
done
cp revision probe-revision runtime/
(cd runtime && sha256sum *.so* probe revision probe-revision > SHA256SUMS)
echo "Set MESA_RUNTIME=$work/runtime for --boot-gpu"
