#!/usr/bin/env bash
# Compare the ordering of project implementations in two clean exports.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=787d2fcab5bd3b1ac1ebc664a1157626309fda05
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

modules=(
    src/graphwar_backend.rs
    src/graphwar_obstacle_manager.rs
    src/graphwar_player_config.rs
    src/graphwar_game_state_manager.rs
    src/graphwar_turn_manager.rs
)
sha256sum --quiet -c - <<'BEFORE'
aed4d97e3ebb52437034e1e22d347616166441cf6718f1a15af17c417f7fe1d4  src/graphwar_backend.rs
c10dbfff185d23e0094c766d42b32da6acf9eb9405fb2136ba13d87a04af5f4a  src/graphwar_obstacle_manager.rs
2db41cd2315d7837dd3348723d531e9be53fdc85c624614ea26c477921558ea6  src/graphwar_player_config.rs
d9e81718234f99e02cb358e0c1585017ca076495f09cfb0b7a9bd8e348f60e26  src/graphwar_game_state_manager.rs
1a6d6c4997e224b319681b4be32eea33ad741bbab0db4ea94e379effb786fe62  src/graphwar_turn_manager.rs
BEFORE
build_variant baseline
for file in "${modules[@]}"; do
    if [[ -n ${IMPL_ORDER_REVISION:-} ]]; then
        [[ $IMPL_ORDER_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$IMPL_ORDER_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
done
sha256sum --quiet -c - <<'AFTER'
b3badc44f2963f226c87cfbbc523a6c7c93fc2df6902d7c102990dab9adcb6c4  src/graphwar_backend.rs
c3fad93cd7ebcf2e2bfbafad67a119178e3bb0607b50341ee2c8f6c9db6eda86  src/graphwar_obstacle_manager.rs
6038572aa2b34b8b55ce7d2f8b555f06f608ecabb799fcb144e2acc74cd5f41b  src/graphwar_player_config.rs
58358ca29f966d6653865e546c56c65f6906dd6484a9e9f5787c5d07422d25d6  src/graphwar_game_state_manager.rs
45dccd4a5dfe69d34af439fedd948c3b6d668108d0723410e08fdb56adae652d  src/graphwar_turn_manager.rs
AFTER
build_variant candidate
