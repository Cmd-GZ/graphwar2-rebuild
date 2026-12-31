#!/usr/bin/env bash
# Run the soldier creation controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=e6966c3127fad0b635cb2d8eecec1f979926b07a
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "56b7061c2defb7a1b8b3e2ad9cd35aa4ec150f0dd34c941552a8f819b3239f36  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${SPAWN_REVISION:-} ]]; then
    [[ $SPAWN_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$SPAWN_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "268ae87a6126004a796d84a6035b06807481d9d03719941d580fbc0c1b0b7fd2  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    sed 's/if let Some(skin) = skin_graphics_opt {$/if let Some(skin) = \&skin_graphics_opt {/' "$out/candidate.rs" > "$g"
    echo "39d064c141508585b6a8cf5abb8b93e326c8f925cdb5cd0498b39c5a928e1f90  $g" | sha256sum --quiet -c -
    build_variant borrow

    sed 's/if let Some(skin) = skin_graphics_opt.clone() {$/if let Some(skin) = \&skin_graphics_opt {\n                let skin = skin.clone();/' "$out/candidate.rs" > "$g"
    echo "e8521c895238cc22bc0d2cdd5ed402aa6b27f0f5f4cab01e8d02da809ded1b22  $g" | sha256sum --quiet -c -
    build_variant ref

    sed '
        s/if let Some(skin) = skin_graphics_opt.clone() {$/if let Some(skin) = \&skin_graphics_opt {/
        s/set_skin_graphics(new_soldier_id, skin);/set_skin_graphics(new_soldier_id, skin.clone());/
    ' "$out/candidate.rs" > "$g"
    echo "5766ce235be1f5f03f7cdd4154f2902a5589de066dc778eb9d23b51bcea78996  $g" | sha256sum --quiet -c -
    build_variant late

    sed '/if let Some(skin) = skin_graphics_opt {$/,+8c\            let effect = if skin_graphics_opt.as_ref().is_some_and(|skin| skin.starts_with(BOT_SKIN_PREFIX)) {\n                EffectType::Ash\n            } else {\n                EffectType::Death\n            };\n            entity_effect_manager.borrow_mut().set_entity_effect(new_soldier_id, effect);' "$out/candidate.rs" > "$g"
    echo "b7ba4ba05c7fb7e11a785fcae33f4f21dea9a9de54b4cd9a8f4f03889c6c726f  $g" | sha256sum --quiet -c -
    build_variant merged

    sed '/^    pub fn add_soldier_to_player(/,/^    }$/ {
        s/team_manager.borrow_mut().get_team(/team_manager.borrow().get_team(/
    }' "$out/candidate.rs" > "$g"
    echo "abb437fa1ebeeac8fd9860d445ae412321032453f1204d7d2f7b14191044ccce  $g" | sha256sum --quiet -c -
    build_variant shared

    sed '/^    pub fn add_soldier_to_player(/,/^    }$/ {
        s/len() < MAX_SOLDIERS_PER_PLAYER/len() <= MAX_SOLDIERS_PER_PLAYER/
    }' "$out/candidate.rs" > "$g"
    echo "db6366b5be4e0e7974a73d1a1ddae2e29e8ce546dee440f9d850669ffd88abb2  $g" | sha256sum --quiet -c -
    build_variant loose
    cp "$out/candidate.rs" "$g"

    build_variant unit7 -Ccodegen-units=7
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    build_variant grouped -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
fi
