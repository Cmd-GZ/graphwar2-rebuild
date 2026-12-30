#!/usr/bin/env bash
# Compare room module lookups, copied entity ids and an early roster release.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=b2e8d15bca9eafc8585b0e88b05198b849349662
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
gsm=src/graphwar_game_state_manager.rs
turn=src/graphwar_turn_manager.rs
mkdir "$out/candidate"
candidate="$out/candidate/game.rs"
if [[ -n ${ACTION_REVISION:-} ]]; then
    [[ $ACTION_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ACTION_REVISION:$gsm" > "$candidate"
else
    cp "$tools/../../$gsm" "$candidate"
fi
printf '%s  %s\n' \
    e15cf51987a2a0018bdab6fdd38cc15d5a4c2b6cd61cef805a05221a5d52f647 "$gsm" \
    14373f1db58a36d944896c26085b9fae1c9271bd078cf9ab0d9606e4e57ee7d7 "$turn" \
    e3841557e914c107628cef901a211e9f15984445952911fed73312fd6c0dfb23 "$candidate" \
    | sha256sum --quiet -c -
build_variant baseline
cp "$candidate" "$gsm"
build_variant candidate
# Isolate loading the ids at the loop head instead of passing *id after borrow_mut.
sed -i '/^    pub fn set_all_alive(/,/^    }$/{
    s/for \([a-z]*_id\) in /for \&\1 in /
    s/\.set_alive(\*/.set_alive(/
}' "$gsm"
test "$(grep -c 'life_manager.borrow_mut().set_alive([a-z]*_id,' "$gsm")" -eq 2
build_variant copied
cp "$candidate" "$gsm"
if [[ $role == arm96 || $role == arm99 ]]; then
    # The roster and messages can agree even if the owner loan ends too soon.
    sed -i '/^            if let Some(owner_player_id) = soldier_manager.borrow().get_soldier_owner(current_soldier_id) {$/c\            let owner = soldier_manager.borrow().get_soldier_owner(current_soldier_id);\n            if let Some(owner_player_id) = owner {' "$gsm"
    grep -q '^            if let Some(owner_player_id) = owner {' "$gsm"
    build_variant early
    cp "$candidate" "$gsm"
fi
cmp "$candidate" "$gsm"
