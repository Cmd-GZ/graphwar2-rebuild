#!/usr/bin/env bash
# Test the offset sample separately from source grouping and inlining.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=5c54b2211fcc93baad4c8ba5a1ea5c70469c7c94
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
t=src/graphwar_turn_manager.rs
c=src/graphwar_module_container.rs
if [[ -n ${ROTATION_REVISION:-} ]]; then
    [[ $ROTATION_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROTATION_REVISION:$t" > "$out/turn.rs"
else
    cp "$tools/../../$t" "$out/turn.rs"
fi
printf '%s  %s\n' \
    14373f1db58a36d944896c26085b9fae1c9271bd078cf9ab0d9606e4e57ee7d7 "$t" \
    e3841557e914c107628cef901a211e9f15984445952911fed73312fd6c0dfb23 src/graphwar_game_state_manager.rs \
    e631d0187a22cbc95ce979f53183a27d351e0cee51335b04a303f12165bb6b3f "$out/turn.rs" \
    | sha256sum --quiet -c -
cp "$c" "$out/registry.rs"

# Keep the receiver alive through the length load in the two controls.
extend_draw() {
    "$ref/venv/bin/python" -B - "$t" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
old = '''        #[cfg(feature = "player-build")]
        let draw = rand::random::<f64>();
        #[cfg(not(feature = "player-build"))]
        let draw = rand::Rng::gen::<f64>(&mut thread_rng());
        for _ in 0..(draw * data.rotation.ids.len() as f64) as usize {'''
new = '''        for _ in 0..(rand::Rng::gen::<f64>(&mut thread_rng()) * data.rotation.ids.len() as f64) as usize {'''
source = path.read_text()
if source.count(old) != 1:
    raise ValueError("expected one offset sample")
path.write_text(source.replace(old, new))
PY
}

build_variant baseline
cp "$out/turn.rs" "$t"
build_variant candidate
sed -i -e 's/^    pub fn initialize_turns(/    pub(crate) fn initialize_turns(/' \
    -e 's/^    pub fn initialize_\(players\|soldiers\)_turns/    fn initialize_\1_turns/' "$t"
grep -q '^    pub(crate) fn initialize_turns(' "$t"
test "$(grep -c '^    fn initialize_\(players\|soldiers\)_turns(' "$t")" = 2
build_variant private
sed '/^    pub fn get_module_wk</i\    #[inline(never)]' "$out/registry.rs" > "$c"
grep -q '^    #\[inline(never)\]' "$c"
build_variant outline
extend_draw
build_variant joined
cp "$out/registry.rs" "$c"
cp "$out/turn.rs" "$t"
extend_draw
build_variant together
cp "$out/turn.rs" "$t"
cmp "$out/turn.rs" "$t"
cmp "$out/registry.rs" "$c"
