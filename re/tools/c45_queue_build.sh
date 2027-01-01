#!/usr/bin/env bash
# Cross two pinned player source edits under a single Linux Rust 1.96 profile.
set -euo pipefail
umask 077
if (( $# != 1 )); then
    echo "usage: bash $0 NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)/re/tools
revision=d5716a714defcc7be56db1c880c1b33cb5000bd2
candidate=2f33cbeaf68baf1cac77fc0e5912def91ad30f21
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
set -- linux96 "$1"
source "$tools/player_codegen.sh"

draw=src/graphwar_draw_util.rs
registry=src/graphwar_module_container.rs
changed=$(git -C "$root" --no-replace-objects diff --name-only "$revision" "$candidate" -- src compat Cargo.toml Cargo.lock)
[[ $changed == "$draw"$'\n'"$registry" ]] || { echo "unexpected player changes: $changed" >&2; exit 1; }
"$RUSTC" -vV
variant() {
    local name=$1
    git -C "$root" --no-replace-objects show "$2:$registry" > "$registry"
    git -C "$root" --no-replace-objects show "$3:$draw" > "$draw"
    sha256sum "$registry" "$draw" src/graphwar_turn_manager.rs > "$out/$name.sources"
    build_variant "$name" -Csymbol-mangling-version=v0 -Csave-temps
    # Remove each retained stage from Cargo's scratch area before changing sources.
    mkdir "$out/$name"
    mv "$CARGO_TARGET_DIR/release/deps"/gw2_rebuild.gw2_rebuild.*.rcgu{,.thin-lto-input,.thin-lto-after-import}.bc "$out/$name/"
}
variant baseline      "$revision"  "$revision"
variant registry_only "$candidate" "$revision"
variant draw_only     "$revision"  "$candidate"
variant candidate     "$candidate" "$candidate"
