#!/usr/bin/env bash
# Run the setup decision controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=44f5376dded43124d08866b1ac937f2af551706c
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "8d8135a5f719bd0366b2c37205841f0b3ea4a081e470663469ea8af33dcbd9a0  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${GATE_REVISION:-} ]]; then
    [[ $GATE_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$GATE_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "56b7061c2defb7a1b8b3e2ad9cd35aa4ec150f0dd34c941552a8f819b3239f36  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    sed '/^    fn both_teams_present(/,/^    }$/ {
        s/for soldier_id in/for \&soldier_id in/
        s/for target_id in/for \&target_id in/
        s/get_team(\*/get_team(/
    }' "$out/candidate.rs" > "$g"
    echo "c0d557252ea3a31479f9427f4ab21ba74f945fdd39d02b6be447c0a191bbf0ab  $g" | sha256sum --quiet -c -
    build_variant refs

    sed '/^    fn both_teams_present(/,/^    }$/ {
        /^            }$/a\            if team1_present \&\& team2_present {return true;}
    }' "$out/candidate.rs" > "$g"
    echo "a6702daabbb2df86ae5c1f3a6d06d44f4f3357b6264803bced10b2ecc2411869  $g" | sha256sum --quiet -c -
    build_variant early

    sed '/^    pub(crate) fn can_start(/,/^    }$/ {
        s/self.both_teams_present() .*$/self.removed_entities.is_empty() \&\& self.both_teams_present()/
    }' "$out/candidate.rs" > "$g"
    echo "83757b036b87a85d8eaad26c765da864e666a141d0afcb837f8ddcb7c588d3c1  $g" | sha256sum --quiet -c -
    build_variant first

    sed '/^    pub(crate) fn can_start(/,/^    }$/ {
        s/self.both_teams_present() .*$/self.both_teams_present()/
    }' "$out/candidate.rs" > "$g"
    echo "2e73eafe75ecd4a69a131ce0f35e627ebf84b3f9e4943f872c8fc32334d5f020  $g" | sha256sum --quiet -c -
    build_variant pending

    sed '/^    pub fn setup_and_start_game(/,/^    }$/ {
        /generator.generate_level();/a\        drop(generator);
    }' "$out/candidate.rs" > "$g"
    echo "fbb7633f2e99adfd43626c251df358e8413d3391d521439f8cfe37805618eb14  $g" | sha256sum --quiet -c -
    build_variant scope

    sed '
        /^    pub(crate) fn can_start(/,+3d
        /^    fn both_teams_present(/,/^    }$/ {
            s/fn both_teams_present/pub(crate) fn can_start/
            /^        team1_present && team2_present$/s/$/ \&\& self.removed_entities.is_empty()/
        }
    ' "$out/candidate.rs" > "$g"
    echo "327f61793637eafb83ba04453aaa2ac4d4ab864bb2da048f13d2f4c370ee3b58  $g" | sha256sum --quiet -c -
    build_variant combined
    cp "$out/candidate.rs" "$g"

    build_variant unit7 -Ccodegen-units=7
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    build_variant grouped -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
fi
