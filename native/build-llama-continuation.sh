#!/usr/bin/env bash
set -euo pipefail

replace=0
if [[ ${1:-} == --replace ]]; then replace=1; shift; fi
if [[ $# != 2 ]]; then
    echo "Usage: bash $0 [--replace] <official llama.cpp backend directory> <continuation parent directory>" >&2
    exit 2
fi

stock=$(realpath "$1")
parent=$(realpath -m "$2")
tag=${stock##*/}
case "$tag" in
    b13056) checksum=7ba79ebb8f9f5181d5de4b25fa272e53c1b2a652343406bbb7795d72b0a8124d ;;
    b13072) checksum=a435ad5d0cf39474e461accc8e3451f80760381d48e7c9a45c924c8c04efff9c ;;
    *) echo "No continuation build is available for llama.cpp $tag." >&2; exit 2 ;;
esac
if [[ ! -f "$stock/libggml-vulkan.so" ]]; then
    echo "Pass the official Vulkan backend directory for llama.cpp $tag." >&2
    exit 2
fi
target="$parent/$tag"
if [[ -e "$target" && "$replace" == 0 ]]; then
    echo "The continuation engine already exists at $target. Close Quantru and use --replace to update it." >&2
    exit 1
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl --fail --silent --show-error --location --retry 2 --output "$work/source.tar.gz" \
    "https://codeload.github.com/ggml-org/llama.cpp/tar.gz/refs/tags/$tag"
echo "$checksum  $work/source.tar.gz" | sha256sum --check --status
tar -xf "$work/source.tar.gz" -C "$work"
source="$work/llama.cpp-$tag"
git -C "$source" apply "$root/llama-continuation.patch"

"${CMAKE:-cmake}" -S "$source" -B "$work/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_BUILD_RPATH_USE_ORIGIN=ON \
    -DLLAMA_BUILD_NUMBER="${tag#b}" -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON \
    -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_UI=OFF
"${CMAKE:-cmake}" --build "$work/build" --target llama-server --parallel "${QUANTRU_BUILD_JOBS:-6}"

mkdir -p "$parent"
bundle=$(mktemp -d "$parent/.llama-continuation.XXXXXX")
trap 'rm -rf -- "$work" "$bundle"' EXIT
cp -a "$work/build/bin/llama-server" "$work/build/bin/"*.so* "$source/LICENSE" "$bundle/"
cp -L "$stock/libggml-vulkan.so" "$bundle/"
LD_LIBRARY_PATH="$bundle" "$bundle/llama-server" --list-devices
if [[ -e "$target" && "$replace" == 1 ]]; then
    if curl --fail --silent --max-time 2 http://127.0.0.1:8765/__version >/dev/null; then
        echo 'Close Quantru before replacing its continuation engine.' >&2
        exit 1
    fi
    backup=$(mktemp -d "$parent/.llama-continuation-previous.XXXXXX")
    mv -T -- "$target" "$backup/$tag"
    if ! mv -T -- "$bundle" "$target"; then
        mv -T -- "$backup/$tag" "$target"
        exit 1
    fi
    rm -rf -- "$backup"
else
    mv -T -- "$bundle" "$target"
fi
echo "Quantru continuation engine available at $target"
