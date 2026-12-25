#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")"
usage() {
    echo 'Usage: ./build.sh [--check | --prepare | --build] [--boot | --debian] [--ref REV] [--mesa mesa-X.Y.Z]'
}
action= profile=desktop ref=HEAD override=
while (( $# )); do
    case "$1" in
        --check|--prepare|--build) [[ -z "$action" ]] || { usage >&2; exit 2; }; action=$1 ;;
        --ref|--mesa)
            (( $# >= 2 )) || { usage >&2; exit 2; }
            if [[ $1 == --ref ]]; then ref=$2; else override=$2; fi
            shift ;;
        --boot|--debian)
            [[ $profile == desktop ]] || { usage >&2; exit 2; }
            profile=${1#--} ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
if [[ -z $action && -t 0 ]]; then
    printf '%s\n' '1  Check the patch queue' '2  Prepare sources' '3  Build desktop Mesa' '4  Build boot Mesa' '5  Stage system Mesa for Debian armhf'
    read -r -p '> ' choice
    case "$choice" in
        1) action=--check ;; 2) action=--prepare ;;
        3) action=--build ;; 4) action=--build; profile=boot ;;
        5) action=--build; profile=debian ;;
        *) exit 2 ;;
    esac
fi
# Only committed recipes are used. A historical recipe carries its own toolchain settings.
revision=$(git rev-parse --verify --end-of-options "$ref^{commit}")
mkdir -p .smoke
tmp=$(mktemp -d "$PWD/.smoke/run.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
git archive "$revision" -- mesa.lock series patches scripts | tar -xf - -C "$tmp"
read -r tag base < "$tmp/mesa.lock"
if [[ -n "$override" ]]; then
    tag="$override"
    base=$(git rev-parse --verify --end-of-options "refs/tags/$tag^{commit}")
fi
[[ "$tag" =~ ^mesa-[0-9]+\.[0-9]+\.[0-9]+$ && "$base" =~ ^[0-9a-f]{40}$ ]]
if [[ $(git rev-parse --verify "refs/tags/$tag^{commit}") != "$base" ]]; then
    echo "Tag $tag does not match the locked commit" >&2
    exit 1
fi
echo "Mesa $tag $base"
echo "Patches $revision"
# Materialize the stack through a private index. Neither branch gets patched commits.
export GIT_INDEX_FILE="$tmp/index"
git read-tree "$base"
count=0
# Older revisions keep patches directly under patches/.
patch_path='^patches/([a-zA-Z0-9][a-zA-Z0-9_-]*/)?[a-zA-Z0-9._-]+\.patch$'
while IFS= read -r patch || [[ -n "$patch" ]]; do
    [[ -z "$patch" || "$patch" == \#* ]] && continue
    if [[ ! "$patch" =~ $patch_path || ! -f "$tmp/$patch" || -L "$tmp/$patch" ||
          -L "$tmp/patches" || -L "$tmp/${patch%/*}" ]]; then
        echo "Invalid or missing patch: $patch" >&2
        exit 1
    fi
    echo "$patch"
    git apply --cached --whitespace=error-all "$tmp/$patch"
    count=$((count + 1))
done < "$tmp/series"
(( count > 0 ))
git diff --cached --check "$base"
tree=$(git write-tree)
echo "Patched tree $tree"
[[ "$action" == --build || "$action" == --prepare ]] || exit 0
out="$PWD/.smoke/$revision/$base"
mkdir -p "$out"
if ! mkdir "$out/in-use"; then
    echo "This recipe is already in use at $out" >&2
    exit 1
fi
trap 'rm -rf -- "$tmp"; rmdir "$out/in-use"' EXIT
# Recreate sources on every invocation, reusing exactly matching object files.
mkdir "$tmp/src"
git checkout-index --all --prefix="$tmp/src/"
unset GIT_INDEX_FILE
mkdir -p "$out/src"
rsync -rlpc --delete "$tmp/src/" "$out/src/"
printf 'mesa %s %s\npatches %s\ntree %s\n' "$tag" "$base" "$revision" "$tree" > "$out/revision"
echo "Source $out/src"
[[ $action == --build ]] || exit 0
bash "$tmp/scripts/runtime.sh" "$out" "$profile" "$tag"
# Each recipe takes about a gigabyte. Keep the last one that built.
for old in .smoke/*/*/; do
    [[ $old =~ ^\.smoke/[0-9a-f]{40}/[0-9a-f]{40}/$ && $PWD/$old != "$out/" && ! -d ${old}in-use ]] || continue
    rm -rf -- "$old"
    rmdir --ignore-fail-on-non-empty "${old%/*/}"
done
