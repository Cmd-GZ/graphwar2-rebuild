#!/usr/bin/env bash
# Run the roster controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=735ff0cbaf7b522d7fa00e65350e8fc20a13a6b3
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "4ade3443e15deea3092068f461a3a4147ffa85e8791b4246adf1979efbbce5f4  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${ROSTER_REVISION:-} ]]; then
    [[ $ROSTER_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROSTER_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "92592cb4a7c9934fe04ff1d233a7a633d0839b23d5c24c7f9adf833132b01442  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    sed '/pub fn request_remove_player(/,/^    }$/ {
        /let player_connection_id = player_manager.borrow()/i\                let player_manager = player_manager.as_ref();
    }' "$out/candidate.rs" > "$g"
    echo "9ee68cadb6587c93b93d052f385059aa897051a297b7b4b0e0c81f18479ba529  $g" | sha256sum --quiet -c -
    build_variant alias

    sed '/pub fn request_remove_player(/,/^    }$/ {
        /let player_connection_id = player_manager.borrow()/,+1c\                let (player_connection_id, leader_connection_id) = {\n                    let players = player_manager.borrow();\n                    (players.get_player_connection_id(player_id), players.get_leader_connection_id())\n                };
    }' "$out/candidate.rs" > "$g"
    echo "f894b9f9353ec6d4d842bd92af73b2607a13265d7ddea9cbbd99f01affc7036b  $g" | sha256sum --quiet -c -
    build_variant single

    sed '/pub fn request_change_team(/,/^    }$/ {
        s/team_manager.borrow_mut().get_team(player_id)/team_manager.borrow().get_team(player_id)/
    }' "$out/candidate.rs" > "$g"
    echo "c6957cc136b96e53678e1855c4dc71df7c5142aa5aedc37945f33b3b7a5f66da  $g" | sha256sum --quiet -c -
    build_variant read

    sed '/pub fn request_change_team(/,/^    }$/ {
        s/for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(player_id) {/let soldiers = soldier_manager.borrow().get_soldiers_from_owner(player_id);\n                    for soldier_id in soldiers {/
    }' "$out/candidate.rs" > "$g"
    echo "ca8c60bea0ca7bf1a572c5f05f0f3b1f4d6632041fc91cccd788cb6d16c11f78  $g" | sha256sum --quiet -c -
    build_variant short

    sed '/pub fn request_new_player(/,/^    }$/ {
        s/get_num_players() < MAX_PLAYERS/get_num_players() <= MAX_PLAYERS/
    }' "$out/candidate.rs" > "$g"
    echo "740350b6d928f6ef2b24fdb33ffec4d69eeeb0fd097dfa8ebf9409122a30b626  $g" | sha256sum --quiet -c -
    build_variant full
    cp "$out/candidate.rs" "$g"

    build_variant unit7 -Ccodegen-units=7
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    build_variant grouped -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
fi
