#!/usr/bin/env bash
# Compare the removal callback and its ID loads without changing the shipped flags.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm96c|arm99|arm99b|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm96c|arm99|arm99b|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=6124df11d54f18ee4131efb277837bf1d1592789
source_layout=player
with_windows=yes
cross_ndk=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
e=src/graphwar_effect_manager.rs
printf '%s  %s\n' \
    3aaa8974473f865693804121f383461883766e6694a2afe5ef143be7e0fa2b58 "$g" \
    7d8255872e475688207b18a8538db6062829a0fd3c27fff527fdbf785c7794fa "$e" \
    | sha256sum --quiet -c -
build_variant baseline
for f in "$g" "$e"; do
    if [[ -n ${REMOVED_REVISION:-} ]]; then
        [[ $REMOVED_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$REMOVED_REVISION:$f" > "$f"
    else
        cp "$tools/../../$f" "$f"
    fi
done
printf '%s  %s\n' \
    2c83ca176dd695285bc4db4726237fb71d13743a8892f4ac3a7c48baf85ec731 "$g" \
    a4188763e86c9763799d37ed248c6f0cd86f8a8da39fd6a2d526dcee3c6beec6 "$e" \
    | sha256sum --quiet -c -
build_variant candidate
if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    sed '/pub fn handle_entity_removed_event(/,/^    }$/ {
        s/match \*event {/match event {/
        s/EntityRemoved(ge::EntityRemovedEvent { entity_id })/EntityRemoved(event)/
        s/!= entity_id/!= event.entity_id/
        s/get_soldiers_from_owner(entity_id)/get_soldiers_from_owner(event.entity_id)/
    }' "$out/candidate.rs" > "$g"
    echo "14324eb3c5106daef2a035a6275a2cf672e52fc6c892d0e9186022c36f64173a  $g" | sha256sum --quiet -c -
    build_variant borrowed
    cp "$out/candidate.rs" "$g"
    cp Cargo.toml "$out/original.toml"
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    cp "$out/original.toml" Cargo.toml
fi
