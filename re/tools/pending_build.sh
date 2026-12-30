#!/usr/bin/env bash
# Rebuild the C-41 scheduling and inlining controls on Linux x86-64.
# Use a new, nonexistent directory, an offline Cargo cache and Rust with the
# aarch64-linux-android target. Dump names are consumed by pending_*_codegen.py.
set -euo pipefail
umask 077
if [[ $# != 5 ]]; then
    echo "usage: $0 NEW_DIR BIN_1_99_1 NDK_R27C BIN_1_96_0 NDK_R27_BETA2" >&2
    exit 2
fi

root=$(git rev-parse --show-toplevel)
source_commit=36a237162b438b662559ed6a1d5ad6176414f92a
out=$(realpath -m "$1")
bin99=$(realpath "$2")
ndk99=$(realpath "$3")
bin96=$(realpath "$4")
ndk96=$(realpath "$5")
export LC_ALL=C CARGO_NET_OFFLINE=true CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-3}"
unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS RUSTC_WRAPPER RUSTC_WORKSPACE_WRAPPER
for key in "${!CARGO_PROFILE_RELEASE_@}" CARGO_BUILD_RUSTFLAGS CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS; do
    if [[ -n ${!key:-} ]]; then
        echo "unset $key to avoid changing the control profile" >&2
        exit 2
    fi
done
mkdir "$out"
mkdir "$out/source"
git -C "$root" archive "$source_commit" | tar xf - -C "$out/source"
echo "$source_commit" > "$out/base"

series() (
    version=$1 tools=$2 ndk=$3 revision=$4 dest=$5 control=${6:-} api=${7:-24}
    if [[ $dest != "$out" && $dest != "$out/ctrl" ]]; then mkdir "$dest"; fi
    cd "$out/source"
    grep -Fx "Pkg.Revision = $revision" "$ndk/source.properties"
    export PATH="$tools:$PATH" RUSTC="$tools/rustc" RUSTDOC="$tools/rustdoc"
    "$RUSTC" -V | grep -F "rustc $version "
    "$tools/cargo" -V | grep -F "cargo $version "
    compiler="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
    export CC_aarch64_linux_android="$compiler/aarch64-linux-android${api}-clang"
    export AR_aarch64_linux_android="$compiler/llvm-ar"
    export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$CC_aarch64_linux_android"
    export CARGO_TARGET_DIR="$dest/target${control:+-$control}" GIT_CEILING_DIRECTORIES="$out"
    target=aarch64-linux-android
    lib="$CARGO_TARGET_DIR/$target/release/libgw2_rebuild.so"
    base=(--release --locked --offline --no-default-features --features player-build
          --target "$target" -p gw2-rebuild --lib)

    build() {
        local name=$1 log=$2
        shift 2
        echo "$version $name"
        local previous=
        if [[ -e $lib ]]; then previous=$(stat -c '%i/%y/%s' -- "$lib"); fi
        if ! "$tools/cargo" rustc "${base[@]}" -- "$@" >"$dest/$log" 2>&1; then
            tail -n 20 "$dest/$log" >&2
            return 1
        fi
        grep -q 'Finished .*release' "$dest/$log"
        if [[ $log == *remark ]]; then
            # This control intentionally keeps the same stripped debug profile.
            # LLVM emits cost records and a notice about missing source lines.
            grep -E 'report_fired_function|^warning:|^error:|^[[:space:]]*Finished' \
                "$dest/$log" > "$dest/$log.filtered"
            mv "$dest/$log.filtered" "$dest/$log"
            if grep '^warning:' "$dest/$log" | grep -Fvx \
                -e 'warning: -C remark requires "-C debuginfo=n" to show source locations' \
                -e 'warning: `gw2-rebuild` (lib) generated 1 warning'; then
                return 1
            fi
        elif grep '^warning:' "$dest/$log"; then
            return 1
        fi
        if [[ ! -s $lib || $(stat -c '%i/%y/%s' -- "$lib") == "$previous" ]]; then
            echo "missing or stale library for $name" >&2
            return 1
        fi
        cp -- "$lib" "$dest/$name.so"
    }

    if [[ -n $control ]]; then
        build "$control" "$control.log"
        if [[ $control == legacyc ]]; then
            build legacyc-v0 legacyc-v0.log -Csymbol-mangling-version=v0
        fi
        exit 0
    fi

    for mode in plain early late both; do
        flags=()
        if [[ $mode == early || $mode == both ]]; then flags+=(-Cllvm-args=-enable-misched=false); fi
        if [[ $mode == late || $mode == both ]]; then flags+=(-Cllvm-args=-enable-post-misched=false); fi
        build "$mode" "$mode.log" "${flags[@]}"
        if [[ $mode == plain ]]; then
            matches=$(nm "$lib" | awk '$3 ~ /(26handle_server_remote_event|GraphwarGameStateManager[0-9]+set_state)(17h[0-9a-f]+E)?$/ { print $3 }')
            mapfile -t symbols <<< "$matches"
            [[ ${#symbols[@]} == 2 ]]
            [[ $matches == *26handle_server_remote_event* && $matches == *GraphwarGameStateManager9set_state* ]]
            functions=$(IFS=,; echo "${symbols[*]}")
            suffix=
        else
            suffix="-$mode"
        fi
        build "traced$suffix" "dumps$suffix" "${flags[@]}" \
            "-Cllvm-args=-filter-print-funcs=$functions" \
            -Cllvm-args=-print-before=inline,machine-scheduler,postmisched \
            -Cllvm-args=-print-after=inline,aarch64-isel,machine-scheduler,postmisched
        cmp "$dest/$mode.so" "$dest/traced$suffix.so"
    done
    build remark remark -Cremark=inline
    cmp "$dest/remark.so" "$dest/plain.so"
    mkdir "$dest/unit"
    for n in 1 4 8; do
        build "unit/cgu$n" "unit/cgu$n-remark" -Ccodegen-units="$n" -Cremark=inline
    done
    for n in 4 8 16; do
        build "unit/off$n" "unit/off$n-remark" -Ccodegen-units="$n" -Clto=off -Cremark=inline
    done
    cd "$dest"
    sha256sum -- *.so dumps* remark unit/*.so unit/*-remark > SHA256SUMS.part
    mv SHA256SUMS.part SHA256SUMS
)
# Change the NDK at API 24, then the API level with the beta NDK.
# Only the top-level crate gets the explicit v0 flag.
mkdir "$out/ctrl"
series 1.96.0 "$bin96" "$ndk96" 27.0.11902837-beta2 "$out/ctrl" legacy29 29
series 1.99.1 "$bin99" "$ndk96" 27.0.11902837-beta2 "$out/ctrl" v99beta29 29
series 1.96.0 "$bin96" "$ndk99" 27.2.12479018 "$out/ctrl" legacyc
series 1.99.1 "$bin99" "$ndk96" 27.0.11902837-beta2 "$out/ctrl" v99beta
(cd "$out/ctrl" && sha256sum -- *.so > SHA256SUMS.part && mv SHA256SUMS.part SHA256SUMS)

series 1.99.1 "$bin99" "$ndk99" 27.2.12479018 "$out"
series 1.96.0 "$bin96" "$ndk96" 27.0.11902837-beta2 "$out/legacy"
