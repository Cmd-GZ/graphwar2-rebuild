#!/usr/bin/env bash
# Run the soldier count controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=b46cd03c0a2d907baa917c605e3171fe7d1642aa
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "92592cb4a7c9934fe04ff1d233a7a633d0839b23d5c24c7f9adf833132b01442  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${COUNT_REVISION:-} ]]; then
    [[ $COUNT_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$COUNT_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "115147a48bfc66d16a469156d8f219fecc8ceab327716910224f5084bccbec64  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    sed '/pub fn set_player_num_soldiers(/,/^    }$/ {
        /if current_num_soldiers < num_soldiers {/,/if current_num_soldiers > num_soldiers {/c\                for _ in current_num_soldiers..num_soldiers {\n                    self.add_soldier_to_player(player_id);\n                }\n                for _ in num_soldiers..current_num_soldiers {\n                    self.remove_soldier_from_player(player_id);\n                }
        /for _ in 0\.\.current_num_soldiers - num_soldiers {/,+3d
    }' "$out/candidate.rs" > "$g"
    echo "62b443dc87366963bc76223c24cb4dc82cc8914a8c94ac055646569a84771b5e  $g" | sha256sum --quiet -c -
    build_variant range

    sed '/pub fn set_player_num_soldiers(/,/^    }$/ {
        /for _ in 0\.\.num_soldiers - current_num_soldiers {/,+2b
        /^                }$/{N;s/}\n                if current_num_soldiers >/} else if current_num_soldiers >/;}
    }' "$out/candidate.rs" > "$g"
    echo "f7a9aa30a9901d8050dd147225125b7ea0f7fb8d2873f10f3e77617ffc7786a7  $g" | sha256sum --quiet -c -
    build_variant elif

    sed '/pub fn set_player_num_soldiers(/,/^    }$/ {
        s/get_soldiers_from_owner(player_id).len();/get_soldiers_from_owner(player_id).len() as u32;/
        /let num_soldiers = num_soldiers as usize;/d
    }' "$out/candidate.rs" > "$g"
    echo "6472d8d8f16837a6a29642de092f03eb99a6093b200590f9842a68b358ec300e  $g" | sha256sum --quiet -c -
    build_variant narrow

    sed '/pub fn set_player_num_soldiers(/,/^    }$/ {
        /let num_soldiers = num_soldiers as usize;/i\                drop(soldier_manager);
    }' "$out/candidate.rs" > "$g"
    echo "cf536e83dbc49fc225a150dbbf2c5684fe5ff98c141a424b419c8b94662247c7  $g" | sha256sum --quiet -c -
    build_variant short

    sed '/pub fn set_player_num_soldiers(/,/^    }$/ {
        s/let num_soldiers = num_soldiers as usize;/let num_soldiers = (num_soldiers as usize).min(MAX_SOLDIERS_PER_PLAYER);/
    }' "$out/candidate.rs" > "$g"
    echo "fe153e6744e54a20b1be4c08cd29d0b0db3ceac92d978d7e4965d7b731d93996  $g" | sha256sum --quiet -c -
    build_variant cap
    cp "$out/candidate.rs" "$g"

    build_variant unit7 -Ccodegen-units=7
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    build_variant grouped -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
fi
