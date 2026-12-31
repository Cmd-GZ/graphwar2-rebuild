#!/usr/bin/env bash
# Check supporting implementation blocks around managers and events.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=2b152670218292e0b6c64d66c9ba339510d83809
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

modules=(
    src/graphwar_color_manager.rs
    src/graphwar_computer_player_manager.rs
    src/graphwar_function_evolutionator.rs
    src/graphwar_event.rs
    src/graphwar_game_recorder.rs
    src/graphwar_plane_pos_manager.rs
)
sha256sum --quiet -c - <<'BEFORE'
5db96612d07be2cbdc5a988b993fab16d485debc0030147d1e6b4ed060023b42  src/graphwar_color_manager.rs
c020277f8b36da52dcc665667137e9a12f81b254f344fa4b74dd56308141d6fe  src/graphwar_computer_player_manager.rs
9c21a10e683eb43871610360e3bfe462b5d06256ff258f461eb061c2a80cf5e4  src/graphwar_function_evolutionator.rs
7856abb9aae8c3e333ebd5cc783c62c26f7351eb8b5102274cd4e9c61a608d69  src/graphwar_event.rs
074632899e904411bd0bb3117e071f94672856d43d725fa374056f3ff06cc116  src/graphwar_game_recorder.rs
43a4cdbbdaac128389aa12ffbb7db6fe4e9e8794454e04c3b7f79f8f47c629c3  src/graphwar_plane_pos_manager.rs
BEFORE
build_variant baseline
for f in "${modules[@]}"; do
    if [[ -n ${MANAGER_ORDER_REVISION:-} ]]; then
        [[ $MANAGER_ORDER_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$MANAGER_ORDER_REVISION:$f" > "$f"
    else
        cp "$root/$f" "$f"
    fi
done
sha256sum --quiet -c - <<'AFTER'
1ff8e63432e19c8c6e3be36d82475edf6a65262e0a88a92f9935db1793a7dd58  src/graphwar_color_manager.rs
6ac9f01bb8d088fc80006996d600229ca93eaebd99449301eac972eab0c0e7c9  src/graphwar_computer_player_manager.rs
bd1436079ff770e51b8fb06f318f3314f968bc69b9f62a6da0814f10c7cb37b6  src/graphwar_function_evolutionator.rs
054bb5257da602d7f4a7e2211161339ddb3825438215c7cce4c0635a7e1b06b9  src/graphwar_event.rs
3dc317ba9407ed21f81c1f143f87d7893dc44f4e25643463343e3b39dd164863  src/graphwar_game_recorder.rs
401c9fe6bdeae704eec6b94daeb5a67c4946f2278aca50610675a91d7f4ce70a  src/graphwar_plane_pos_manager.rs
AFTER
build_variant candidate
