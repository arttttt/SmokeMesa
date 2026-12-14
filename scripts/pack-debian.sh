#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Turn an unmodified --debian staging directory into the five armhf packages.
set -euo pipefail
stage=$(realpath "${1:?Pass the Debian Mesa staging directory}")
cd "$(dirname "$0")/.."
recipe=$(awk '$1 == "patches" { print $2 }' "$stage/revision")
[[ $recipe =~ ^[0-9a-f]{40}$ ]]
epoch=$(git show -s --format=%ct "$recipe")
pack_epoch=$(git log -1 --format=%ct -- scripts/pack-debian.sh)
maintainer=$(git show -s --format='%an <%ae>' "$recipe")
out=$(mktemp -d "$stage/../packages.XXXXXXXX")
out=$(realpath "$out")
docker run --rm -i --network none --user "$(id -u):$(id -g)" \
    -e SOURCE_DATE_EPOCH="$epoch" -e PACK_EPOCH="$pack_epoch" -e MAINTAINER="$maintainer" \
    -v "$stage:/stage:ro" -v "$out:/out" \
    debian:bookworm-slim bash -seu <<'PACKAGE' >&2
set -o pipefail
umask 022
cd /stage
read -r _ tag _ < revision
version=${tag#mesa-}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
release="$version-0smoke$SOURCE_DATE_EPOCH.$PACK_EPOCH"
lib=usr/lib/arm-linux-gnueabihf
base='libc6 (>= 2.38), libgcc-s1, libdrm2 (>= 2.4.121), libexpat1'
xcb='libxcb1, libxcb-dri3-0 (>= 1.17), libxcb-present0 (>= 1.17), libxcb-xfixes0'
gallium="mesa-libgallium (= $release)"
gbm="libgbm1 (= $release)"
package() {
    local pkg=$1 deps=$2 provides=$3
    shift 3
    local dir=/tmp/$pkg doc=usr/share/doc/$pkg
    mkdir -p "$dir/DEBIAN" "$dir/$doc"
    cp -a --parents "$@" "$dir/"
    if [[ $pkg == libglx-mesa0 ]]; then
        ln -s libGLX_mesa.so.0 "$dir/$lib/libGLX_indirect.so.0"
    fi
    # Debian slim only keeps copyright files under /usr/share/doc.
    cat license.rst licenses/[A-Z]* licenses/exceptions/* > "$dir/$doc/copyright"
    if [[ $pkg == mesa-libgallium ]]; then
        install -Dm644 revision "$dir/usr/share/smokemesa/revision"
    fi
    cat > "$dir/DEBIAN/control" <<CONTROL
Package: $pkg
Source: smokemesa
Version: $release
Architecture: armhf
Multi-Arch: same
Maintainer: $MAINTAINER
Section: libs
Priority: optional
Installed-Size: $(du -sk "$dir/usr" | cut -f1)
Depends: $deps
Homepage: https://github.com/arttttt/SmokeMesa
Description: SmokeMesa Tegra graphics stack ($pkg)
 Mesa built for Debian armhf with Nouveau, Tegra and the SmokeMesa patches.
CONTROL
    if [[ -n $provides ]]; then echo "Provides: $provides" >> "$dir/DEBIAN/control"; fi
    if [[ $pkg != libgl1-mesa-dri ]]; then
        echo 'activate-noawait ldconfig' > "$dir/DEBIAN/triggers"
    fi
    (cd "$dir"; find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
    dpkg-deb --root-owner-group -Zxz -z3 --build "$dir" /out/
}
test -f "$lib/dri/nouveau_dri.so"
test -f "$lib/dri/tegra_dri.so"
package mesa-libgallium "$base, $xcb, libxcb-sync1, libxshmfence1, libstdc++6, zlib1g" libglapi-mesa \
    "$lib/libgallium-$version.so"
package libgbm1 "$base, $gallium" '' \
    "$lib"/libgbm.so.1* "$lib/gbm/dri_gbm.so"
package libegl-mesa0 "$base, $xcb, $gallium, $gbm, libwayland-client0 (>= 1.23), libx11-6, libx11-xcb1, libxcb-randr0, libxcb-shm0" libegl-vendor \
    "$lib"/libEGL_mesa.so.0* usr/share/glvnd/egl_vendor.d/50_mesa.json
package libgl1-mesa-dri "libc6, libgcc-s1, $gallium, $gbm" '' "$lib/dri" usr/share/drirc.d
package libglx-mesa0 "$base, $xcb, $gallium, libgl1-mesa-dri (= $release), libx11-6, libx11-xcb1, libxcb-glx0, libxcb-shm0, libxext6, libxxf86vm1" libglx-vendor \
    "$lib"/libGLX_mesa.so.0*
PACKAGE
cp "$stage/revision" "$out/"
(cd "$out"; sha256sum ./*.deb revision > SHA256SUMS)
echo "$out"
