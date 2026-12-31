#!/usr/bin/env bash
# Sourced after the driver sets tools and revision. Only write under a new build root.
if (( $# != 2 )); then
    echo "usage: bash $0 {arm96|arm99|linux96|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
role=$1
if [[ $role == arm96c || $role == arm99b ]]; then
    [[ ${cross_ndk:-no} == yes ]] || { echo "unsupported profile: $role" >&2; exit 2; }
fi
root=$(git -C "$tools" rev-parse --show-toplevel)
: "${revision:?expected a pinned commit}"
[[ $revision =~ ^[0-9a-f]{40}$ ]]
ref=$root/.reference
case "$role" in
    arm96|arm96c)
        tc=$ref/rust-1.96-android/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu ;;
    linux96)
        tc=$ref/rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu ;;
    win96)
        [[ ${with_windows:-no} == yes ]] || { echo "unsupported profile: $role" >&2; exit 2; }
        tc=$ref/rust-1.96-windows/toolchain ;;
    linux99|arm99|arm99b)
        tc=$ref/rustup/toolchains/stable-x86_64-unknown-linux-gnu ;;
    *) echo "unknown profile: $role" >&2; exit 2 ;;
esac
case $role in
    *96|arm96c) version="1.96.0 (ac68faa20 2026-05-25)" ;;
    *99|arm99b) version="1.99.1 (58cf8f9c3 2026-10-13)" ;;
esac
export RUSTC="$tc/bin/rustc" RUSTDOC="$tc/bin/rustdoc" PATH="$tc/bin:$PATH"
"$RUSTC" --version | grep -Fx "rustc $version"
export CARGO_HOME="$ref/cargo-home" CARGO_BUILD_JOBS=4 CARGO_NET_OFFLINE=true
unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS RUSTC_WRAPPER RUSTC_WORKSPACE_WRAPPER \
    CARGO_BUILD_RUSTFLAGS CARGO_TARGET_{AARCH64_LINUX_ANDROID,X86_64_UNKNOWN_LINUX_GNU}_RUSTFLAGS
target=()
ext=so
library=libgw2_rebuild.so
if [[ $role == win96 ]]; then
    cc=$ref/toolkits/llvm-mingw-20240917-ucrt-ubuntu-20.04-x86_64/bin
    test -x "$cc/x86_64-w64-mingw32-gcc"
    export PATH="$tc/bin:$cc:$PATH"
    unset CARGO_TARGET_X86_64_PC_WINDOWS_GNU_RUSTFLAGS
    export CC_x86_64_pc_windows_gnu=x86_64-w64-mingw32-gcc
    export CXX_x86_64_pc_windows_gnu=x86_64-w64-mingw32-g++
    export AR_x86_64_pc_windows_gnu=x86_64-w64-mingw32-ar
    export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER="$CC_x86_64_pc_windows_gnu"
    target=(--target x86_64-pc-windows-gnu)
    ext=dll
    library=gw2_rebuild.dll
elif [[ $role == arm* ]]; then
    case $role in
        arm96|arm99b)
            ndk=$ref/rust-1.96-android/android-ndk-r27-beta2
            pkg=27.0.11902837-beta2 ;;
        arm99|arm96c)
            ndk=$ref/toolkits/android-ndk-r27c
            pkg=27.2.12479018 ;;
    esac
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
lib=$CARGO_TARGET_DIR/${target[1]:-}/release/$library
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
    local name=$1 previous=none log=$out/$1.log features=player-build
    shift
    if [[ ${1:-} == --video-codecs ]]; then
        features+=,video-codecs
        shift
    fi
    if [[ -s "$lib" ]]; then previous=$(stat -c '%i/%y/%s' -- "$lib"); fi
    "$tc/bin/cargo" rustc --locked --offline --release -p gw2-rebuild --lib \
        --no-default-features --features "$features" "${target[@]}" -- "$@" >"$log" 2>&1 \
        || { tail -n 20 "$log" >&2; return 1; }
    grep -q 'Finished .*release' "$log"
    if grep -m 4 -E '^warning:|^error:' "$log"; then return 1; fi
    [[ -s "$lib" && $previous != "$(stat -c '%i/%y/%s' -- "$lib")" ]]
    cp "$lib" "$out/$name.$ext"
    (cd "$out"; sha256sum "$name.$ext")
}
