#!/usr/bin/env bash
# Compare team survival scans on the same exported player.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=3d9b171d5254d3c74c695fb35141b42047f17aaa
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
if [[ -n ${SURVIVAL_REVISION:-} ]]; then
    [[ $SURVIVAL_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$SURVIVAL_REVISION:$g" > "$out/candidate.rs"
else
    cp "$tools/../../$g" "$out/candidate.rs"
fi
printf '%s  %s\n' \
    410633d83d2b9fbb76acdcad9dbc01429fba722a7083c9033942e28a1bd5d842 "$g" \
    3aaa8974473f865693804121f383461883766e6694a2afe5ef143be7e0fa2b58 "$out/candidate.rs" \
    fc00cac23fb29cfadcdf6b52799541081fab806a28962e12636aca08c24d9b2e src/graphwar_life_manager.rs \
    | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
build_variant baseline
cp "$out/candidate.rs" "$g"
build_variant candidate
if [[ $role == arm96 ]]; then
    seven=(-Ccodegen-units=7)
    both=("${seven[@]}" -Cllvm-args=-inline-threshold=200)
    build_variant seven "${seven[@]}"
    build_variant both "${both[@]}"

    # Restrict visibility without changing which crate types Cargo emits.
    life=src/graphwar_life_manager.rs
    cp "$life" "$out/life.rs"
    sed -i 's/pub fn get_all_entities(\&self) -> Vec<u32>/pub(crate) fn get_all_entities(\&self) -> Vec<u32>/' "$life"
    grep -Fq 'pub(crate) fn get_all_entities(&self) -> Vec<u32>' "$life"
    build_variant internal
    build_variant internal7 "${seven[@]}"
    cp "$out/life.rs" "$life"

    # Now restrict the artifact type with the original visibility.
    cp Cargo.toml "$out/full.toml"
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    grep -Fxq 'crate-type = ["cdylib"]' Cargo.toml
    build_variant only
    build_variant only7 "${seven[@]}"
    build_variant onlyboth "${both[@]}"
    sed '/^    pub fn get_alive_teams(/,/^    }$/{
        s/let mut team1_alive = false;/let mut alive = (false, false);/
        /let mut team2_alive = false;/d
        s/team1_alive = true/alive.0 = true/
        s/team2_alive = true/alive.1 = true/
        s/(team1_alive, team2_alive)/alive/
    }' "$out/candidate.rs" > "$g"
    grep -Fq 'GraphwarTeam::Team2 => alive.1 = true' "$g"
    build_variant tuple7 "${seven[@]}"
    cp "$out/baseline.rs" "$g"
    build_variant old7 "${seven[@]}"
    cp "$out/full.toml" Cargo.toml
    cp "$out/candidate.rs" "$g"
fi
cmp "$out/candidate.rs" "$g"
