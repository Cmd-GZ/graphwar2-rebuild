#!/usr/bin/env bash
# Keep the package name fixed and vary the library name and the rlib output separately.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(plain|video)$ ]]; then
    echo "usage: bash $0 {plain|video} NEW_DIRECTORY" >&2
    exit 2
fi
flavor="$1"
set -- arm96 "$2"
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=2ae974c5f699fffb9fb5e4e1c140fdd2c248f4ec
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS='-C link-arg=-Wl,-z,max-page-size=16384'
export CXX_aarch64_linux_android="$cc/aarch64-linux-android29-clang++"
export BINDGEN_EXTRA_CLANG_ARGS_aarch64_linux_android="--target=aarch64-linux-android29 --sysroot=$(dirname "$cc")/sysroot"
features=player-build
if [[ $flavor == video ]]; then features+=,video-codecs; fi
cp Cargo.toml "$out/original.toml"
for name in gw2_rebuild graphwarrust; do
    for types in both cdylib; do
        cp "$out/original.toml" Cargo.toml
        sed -i "s/^name = \"gw2_rebuild\"$/name = \"$name\"/" Cargo.toml
        if [[ $types == cdylib ]]; then
            sed -i 's/^crate-type = \["cdylib", "rlib"\]$/crate-type = ["cdylib"]/' Cargo.toml
            grep -Fx 'crate-type = ["cdylib"]' Cargo.toml
        else
            grep -Fx 'crate-type = ["cdylib", "rlib"]' Cargo.toml
        fi
        grep -Fx "name = \"$name\"" Cargo.toml
        lib="$CARGO_TARGET_DIR/aarch64-linux-android/release/lib$name.so"
        before=none
        if [[ -f $lib ]]; then before=$(stat -c '%i/%y/%s' -- "$lib"); fi
        tag="$name-$types"
        "$tc/bin/cargo" rustc --locked --offline --release -p gw2-rebuild --lib \
            --no-default-features --features "$features" "${target[@]}" > "$out/$tag.log" 2>&1 \
            || { tail -24 "$out/$tag.log"; exit 1; }
        grep -q 'Finished .*release' "$out/$tag.log"
        if grep -m 4 -E '^warning:|^error:' "$out/$tag.log"; then exit 1; fi
        [[ -s "$lib" && $before != "$(stat -c '%i/%y/%s' -- "$lib")" ]]
        cp -- "$lib" "$out/$tag.so"
        (cd "$out"; sha256sum "$tag.so")
    done
done
cp "$out/original.toml" Cargo.toml
cd "$root"
"$ref/venv/bin/python" -B "$tools/pending_fire_history.py" --layout "$flavor" "$out" | tee "$out/trace.log"
