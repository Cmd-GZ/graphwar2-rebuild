#!/usr/bin/env bash
# Sourced after the driver sets tools and revision. Only write under a new build root.
if (( $# != 2 )); then
    echo "usage: bash $0 {arm96|arm99|linux96|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
role=$1
root=$(git -C "$tools" rev-parse --show-toplevel)
: "${revision:?expected a pinned commit}"
[[ $revision =~ ^[0-9a-f]{40}$ ]]
ref=$root/.reference
case "$role" in
    arm96)
        ndk=$ref/rust-1.96-android/android-ndk-r27-beta2
        pkg=27.0.11902837-beta2
        tc=$ref/rust-1.96-android/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu ;;
    linux96)
        tc=$ref/rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu ;;
    linux99|arm99)
        ndk=$ref/toolkits/android-ndk-r27c
        pkg=27.2.12479018
        tc=$ref/rustup/toolchains/stable-x86_64-unknown-linux-gnu ;;
    *) echo "unknown profile: $role" >&2; exit 2 ;;
esac
case $role in
    *96) version="1.96.0 (ac68faa20 2026-05-25)" ;;
    *99) version="1.99.1 (58cf8f9c3 2026-10-13)" ;;
esac
export RUSTC="$tc/bin/rustc" RUSTDOC="$tc/bin/rustdoc" PATH="$tc/bin:$PATH"
"$RUSTC" --version | grep -Fx "rustc $version"
export CARGO_HOME="$ref/cargo-home" CARGO_BUILD_JOBS=4 CARGO_NET_OFFLINE=true
unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS RUSTC_WRAPPER RUSTC_WORKSPACE_WRAPPER \
    CARGO_BUILD_RUSTFLAGS CARGO_TARGET_{AARCH64_LINUX_ANDROID,X86_64_UNKNOWN_LINUX_GNU}_RUSTFLAGS
target=()
if [[ $role == arm* ]]; then
    grep -Fx "Pkg.Revision = $pkg" "$ndk/source.properties"
    cc=$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin
    export CC_aarch64_linux_android="$cc/aarch64-linux-android29-clang"
    export AR_aarch64_linux_android="$cc/llvm-ar"
    export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$CC_aarch64_linux_android"
    target=(--target aarch64-linux-android)
fi
mkdir -- "$2"
out=$(cd "$2" && pwd -P)
export CARGO_TARGET_DIR="$out/target" GIT_CEILING_DIRECTORIES="$out"
lib=$CARGO_TARGET_DIR/${target[1]:-}/release/libgw2_rebuild.so
if [[ ${source_layout:-workspace} == player ]]; then
    "$ref/venv/bin/python" -B "$root/re/tools/clean_player.py" --export "$out/source" --commit "$revision"
    [[ ! -e "$out/source/re" ]]
else
    mkdir "$out/source"
    git -C "$root" archive --format=tar "$revision" Cargo.toml Cargo.lock compat src \
        re/Cargo.toml re/build.rs re/src | tar -xf - -C "$out/source"
fi
cd "$out/source"

build_variant() {
    local name=$1 previous=none log=$out/$1.log
    shift
    if [[ -s "$lib" ]]; then previous=$(stat -c '%i/%y/%s' -- "$lib"); fi
    "$tc/bin/cargo" rustc --locked --offline --release -p gw2-rebuild --lib \
        --no-default-features --features player-build "${target[@]}" -- "$@" >"$log" 2>&1 \
        || { tail -n 20 "$log" >&2; return 1; }
    grep -q 'Finished .*release' "$log"
    if grep -m 4 -E '^warning:|^error:' "$log"; then return 1; fi
    [[ -s "$lib" && $previous != "$(stat -c '%i/%y/%s' -- "$lib")" ]]
    cp "$lib" "$out/$name.so"
    (cd "$out"; sha256sum "$name.so")
}
