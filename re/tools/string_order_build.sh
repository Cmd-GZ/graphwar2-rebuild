#!/usr/bin/env bash
# Compare Linux String ownership in a disposable, standalone player export.
set -euo pipefail
umask 077
if (( $# != 1 )); then
    echo "usage: bash $0 NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=bf9371d21430f48082f7a1dbdc1cb88e83c0f27e
source_layout=player
set -- linux96 "$1"
source "$tools/player_codegen.sh"
export RUSTFLAGS=-Csymbol-mangling-version=v0
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
handler=src/graphwar_remote_event_handler.rs
py="$ref/venv/bin/python"
"$py" -B "$tools/string_order_variants.py" "$handler" "$out/variants"
cmp "$handler" "$out/variants/plain.rs"
args=()

build() {
    local role_flag=$1 id=$2
    shift 2
    build_variant "$id" "$@"
    args+=("--$role_flag" "$out/$id.so")
}

build early regular
build deferred o2 -Copt-level=2
build early-tag off -Clto=off
build early one -Ccodegen-units=1
build early frame -Cdebug-assertions=no -Cforce-frame-pointers=yes
build early-tag opt-s -Copt-level=s
build early-tag-call opt-z -Copt-level=z
build early-tag opt-1 -Copt-level=1
build early lines -Cdebuginfo=line-tables-only
build early debuginfo -Cdebuginfo=2
build early overflow -Coverflow-checks=on
build early checked -Cdebug-assertions=yes
build early-tag opt2-off -Copt-level=2 -Clto=off
build early opt2-one -Copt-level=2 -Ccodegen-units=1

# The profile also applies to dependencies. Use a separate target for each.
for profile in thin two fat; do
    (
        export CARGO_TARGET_DIR="$out/profile-$profile"
        lib="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
        if [[ $profile == two ]]; then
            export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
        else
            export CARGO_PROFILE_RELEASE_LTO=$profile
        fi
        build_variant "full-$profile"
    )
    kind=early
    if [[ $profile == two ]]; then kind=deferred; fi
    args+=("--$kind" "$out/full-$profile.so")
done

for kind in pattern strong loan key fields late local manager move; do
    cp "$out/variants/$kind.rs" "$handler"
    build early "src-$kind"
    build deferred "src2-$kind" -Copt-level=2
done
cp "$out/variants/plain.rs" "$handler"
build_variant repeat
cmp "$out/regular.so" "$out/repeat.so"
(( ${#args[@]} == 70 ))
cd "$root"
"$py" -B "$tools/string_info_unwind.py" --check --negative "${args[@]}" | tee "$out/trace.log"
[[ $(grep -c '^checked ' "$out/trace.log") == 37 ]]
(cd "$out"; sha256sum variants/*.rs ./*.so ./*.log > SHA256SUMS)
