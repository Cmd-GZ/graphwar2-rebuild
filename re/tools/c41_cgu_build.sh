#!/usr/bin/env bash
# Compare the two listener revisions under the same Android player profile.
set -euo pipefail
umask 077
if (( $# != 1 )); then
    echo "usage: bash $0 NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=2f33cbeaf68baf1cac77fc0e5912def91ad30f21
candidate=38209e577728e6f7c15cd65326c30c72af66eec5
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
set -- arm96 "$1"
source "$tools/player_codegen.sh"

server=src/graphwar_game_server.rs
handler=src/graphwar_server_connection_handler.rs
changed=$(git -C "$root" diff --name-only "$revision" "$candidate" -- src compat Cargo.toml Cargo.lock)
[[ $changed == "$server"$'\n'"$handler" ]] || { echo "unexpected player changes: $changed" >&2; exit 1; }

build_side() {
    local side=$1 dir=$out/$1
    mkdir "$dir"
    sha256sum "$server" "$handler" > "$dir/sources.sha256"
    build_variant "$side" -Csave-temps -Cllvm-args=-pass-remarks=inline -Cllvm-args=-pass-remarks-missed=inline
    mv "$out/$side.so" "$dir/lib.so"
    mv "$out/$side.log" "$dir/build.log"
    mv "$CARGO_TARGET_DIR/aarch64-linux-android/release/deps"/gw2_rebuild.gw2_rebuild.*.rcgu{,.no-opt,.thin-lto-input}.bc "$dir/"
}

build_side before_bind
for module in "$server" "$handler"; do
    git -C "$root" show "$candidate:$module" > "$module"
done
build_side after_bind
cd "$root"
"$ref/venv/bin/python" -B "$tools/c41_cgu_inline_diag.py" --check --negative \
    --before "$out/before_bind" --after "$out/after_bind"
