#!/usr/bin/env bash
# Run the admission and room-name controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=9aa690ae1dbcc252a9a69e48266feac21546e1ad
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "162b56a62a90933c6479e8e33b811b9775c83333f61299eb2b09cb85bda96f3d  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${ADMISSION_REVISION:-} ]]; then
    [[ $ADMISSION_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ADMISSION_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "4ade3443e15deea3092068f461a3a4147ffa85e8791b4246adf1979efbbce5f4  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    # Contrast copying the id, dropping the player handle and borrowing the queue.
    sed '/pub fn handle_new_connection_event(/,/^    }$/ {
        s/match \*event {/match event {/
        s/NewConnection(ge::NewConnectionEvent { connection_id })/NewConnection(event)/
        s/push(connection_id);/push(event.connection_id);/
        s/{ connection_id, reason: None }/{ connection_id: event.connection_id, reason: None }/
    }' "$out/candidate.rs" > "$g"
    echo "38625e381f568f25ce9ebb59a81ac971c5c6038baead00c20552bff4fcb2bc0d  $g" | sha256sum --quiet -c -
    build_variant ref
    sed '/pub fn handle_new_connection_event(/,/^    }$/ {
        s/if player_manager.borrow().get_num_players() < MAX_PLAYERS as u32 {/let count = player_manager.borrow().get_num_players();\n                            drop(player_manager);\n                            if count < MAX_PLAYERS as u32 {/
    }' "$out/candidate.rs" > "$g"
    echo "6d85a609a2cc58c26ea01a8ce1794d3e09aafd796f2e4c905df143ae926fb80d  $g" | sha256sum --quiet -c -
    build_variant release
    sed '/fn send_game_name_info(/,/^    }$/ {
        /self\.event_queue\.borrow_mut/i\        let game_name = self.game_name.clone();
        s/game_name: self.game_name.clone(),/game_name,/
    }' "$out/candidate.rs" > "$g"
    echo "afb4598953e87e6c893f01cc6560a6a0940464510b22d42f1050bba52335b8f9  $g" | sha256sum --quiet -c -
    build_variant preclone
    cp "$out/candidate.rs" "$g"

    build_variant unit7 -Ccodegen-units=7
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    build_variant grouped -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
fi
