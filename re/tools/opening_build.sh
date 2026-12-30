#!/usr/bin/env bash
# Build ordinary and temporarily outlined opening routines in standalone exports.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=ef36cbcd3e3f686bc409fbc68dc5cbd76b25df7b
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
gsm=graphwar_game_state_manager.rs
turn=graphwar_turn_manager.rs
mkdir "$out/candidate"
for file in "$gsm" "$turn"; do
    if [[ -n ${OPENING_REVISION:-} ]]; then
        [[ $OPENING_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$OPENING_REVISION:src/$file" > "$out/candidate/$file"
    else
        cp "$tools/../../src/$file" "$out/candidate/"
    fi
done
(
    cd "$out/candidate"
    printf '%s  %s\n' \
        e15cf51987a2a0018bdab6fdd38cc15d5a4c2b6cd61cef805a05221a5d52f647 "$gsm" \
        14373f1db58a36d944896c26085b9fae1c9271bd078cf9ab0d9606e4e57ee7d7 "$turn" \
        | sha256sum --quiet -c -
)

mkdir "$out/baseline"
cp "src/$gsm" "src/$turn" "$out/baseline/"
for side in baseline candidate; do
    src="$out/$side"
    cp "$src/$gsm" "$src/$turn" src/
    build_variant "$side"
    build_variant "$side-v0" -Csymbol-mangling-version=v0
    sed -i '/^    pub fn initialize_turns(/i\    #[inline(never)]' "src/$turn"
    if [[ $side == candidate ]]; then
        sed -i '/^    fn clear_functions(/i\    #[inline(never)]' "src/$gsm"
    fi
    build_variant "$side-outlined" -Csymbol-mangling-version=v0
done
cp "$src/$gsm" "$src/$turn" src/
if [[ $role == arm96 ]]; then
    # Same calls and final event fields, with a second mutable loan.
    cp "$out/baseline/$turn" "src/$turn"
    sed -i '/^        turn_manager\.borrow_mut()\.initialize_turns();$/a\        turn_manager.borrow_mut().next_turn();' "src/$gsm"
    build_variant split -Csymbol-mangling-version=v0
    cp "$src/$gsm" "$src/$turn" src/

    # Isolate visibility from the compiler's decision to keep a callable body.
    sed -i 's/^    pub fn initialize_\(players\|soldiers\)_turns/    fn initialize_\1_turns/' "src/$turn"
    build_variant private
    sed -i 's/^    pub fn initialize_turns/    pub(crate) fn initialize_turns/' "src/$turn"
    build_variant restricted
    cp "$src/$turn" src/
fi
cmp "$src/$gsm" "src/$gsm"
cmp "$src/$turn" "src/$turn"
