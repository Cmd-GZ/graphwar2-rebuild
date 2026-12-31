#!/usr/bin/env bash
# Compare the baseline, per-tier caller locations, and independent calls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=e112217da42b0b8ea46b58d4de3881e247c10b1f
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

root_node=src/graphwar_root_node.rs
manager=src/graphwar_computer_player_manager.rs
echo "044547b4e25dfd54fc012c3633ee4e39f02afa75e809de81fae027b62e3d9525  $root_node" | sha256sum --quiet -c -
echo "c4f5be1f320d309838b5f054ba0ec3f32e61ef974bb71cb5dab67bd24fac8dd0  $manager" | sha256sum --quiet -c -
build_variant baseline
for file in "$root_node" "$manager"; do
    if [[ -n ${BOT_CALL_REVISION:-} ]]; then
        [[ $BOT_CALL_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$BOT_CALL_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
done
echo "e3ee56056daac98d0f0f25196429568e1baebc07fb6f21bd7926edd13c8b41b0  $root_node" | sha256sum --quiet -c -
echo "c020277f8b36da52dcc665667137e9a12f81b254f344fa4b74dd56308141d6fe  $manager" | sha256sum --quiet -c -
cp "$root_node" "$out/root.rs"
"$ref/venv/bin/python" -B - "$root_node" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
s = p.read_text()
annotation = "    #[inline(always)]\n"
method = "    fn on_request_add_bot(&mut self, strength: u32)"
if s.count(annotation + method) != 1:
    raise SystemExit("unexpected bot hook")
p.write_text(s.replace(annotation + method, method))
PY
echo "2d3d7dd347e6b2596b3dcba99dce55c925821b6313b8457943d98dcd82361c11  $root_node" | sha256sum --quiet -c -
build_variant shared
cp "$out/root.rs" "$root_node"
build_variant candidate
