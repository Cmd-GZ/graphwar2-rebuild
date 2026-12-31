#!/usr/bin/env bash
# Hold the player tree fixed while testing local requests and remote reports.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=39c50ce852c81864f58e2d376aa508a6506972fb
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
r=src/graphwar_remote_event_handler.rs
for f in "$g" "$r"; do
    if [[ -n ${SUBMISSION_REVISION:-} ]]; then
        [[ $SUBMISSION_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$SUBMISSION_REVISION:$f" > "$out/${f##*/}"
    else
        cp "$tools/../../$f" "$out/${f##*/}"
    fi
done
game=$out/${g##*/}
remote=$out/${r##*/}
printf '%s  %s\n' \
    e3841557e914c107628cef901a211e9f15984445952911fed73312fd6c0dfb23 "$g" \
    ef381d9ccb6f5dabfd88bc5c21687044f9ca76929c1ffcef77426e87aa47afcd "$r" \
    e631d0187a22cbc95ce979f53183a27d351e0cee51335b04a303f12165bb6b3f src/graphwar_turn_manager.rs \
    5fe82a0734bbac21c06c7e052cffb041bf62bd7befcb0b373769e121ba159b70 "$game" \
    ab4cdf3e85a42bbbc699b2aa52f22a21269560cc7f33e7230e94b80d2793be5c "$remote" \
    | sha256sum --quiet -c -

# Apply both options to the player crate only. They are experimental controls.
controlled() {
    build_variant "$1" -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
}

build_variant baseline
if [[ $role == arm96 ]]; then controlled prior-controlled; fi
cp "$game" "$g"
cp "$remote" "$r"
build_variant candidate
if [[ $role == arm96 ]]; then
    build_variant seven -Ccodegen-units=7
    build_variant threshold -Cllvm-args=-inline-threshold=200
    controlled both
fi

# Keep the owner loan but copy the ID at closure entry.
sed '/^    pub fn request_fire_function(/,/^    }$/{
    s/retain(|soldier_id|/retain(|\&soldier_id|/
    s/get_soldier_owner(\*soldier_id)/get_soldier_owner(soldier_id)/
    s/ { soldier_id: \*soldier_id }/ { soldier_id }/
}' "$game" > "$g"
grep -Fq 'pending_fire.retain(|&soldier_id|' "$g"
build_variant copied
if [[ $role == arm96 ]]; then controlled copied-controlled; fi

# Move the shared release ahead of the notification.
sed '/^    pub fn request_fire_function(/,/^    }$/{
    s/if let Some(owner_player_id) = soldier_manager.borrow().get_soldier_owner(\*soldier_id) {/let owner = soldier_manager.borrow().get_soldier_owner(*soldier_id);\n            if let Some(owner_player_id) = owner {/
}' "$game" > "$g"
grep -Fq 'let owner = soldier_manager.borrow().get_soldier_owner(*soldier_id);' "$g"
build_variant early

# Expose report_fired_function to measure the call boundary independently.
sed '/^    pub fn report_fired_function/i\    #[inline(never)]' "$game" > "$g"
grep -Fq '    #[inline(never)]' "$g"
build_variant outline
if [[ $role == arm96 ]]; then build_variant seven-outline -Ccodegen-units=7; fi
cp "$game" "$g"
cmp "$game" "$g"
cmp "$remote" "$r"
