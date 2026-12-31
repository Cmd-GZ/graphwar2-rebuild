#!/usr/bin/env bash
# Check the three final GameState callbacks on a clean player export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=f98914d57fdb9a7a8533eeabda9603bc34316c3f
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
e=src/graphwar_entity_effect_manager.rs
printf '%s  %s\n' \
    2c83ca176dd695285bc4db4726237fb71d13743a8892f4ac3a7c48baf85ec731 "$g" \
    7ee679a6d132ba310cbd58c5d6a8b3df4764f6c7da6e2842c62150940035d7f2 "$e" \
    | sha256sum --quiet -c -
build_variant baseline
for f in "$g" "$e"; do
    if [[ -n ${TAIL_REVISION:-} ]]; then
        [[ $TAIL_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$TAIL_REVISION:$f" > "$f"
    else
        cp "$tools/../../$f" "$f"
    fi
done
printf '%s  %s\n' \
    a3912d37d0967bc261784fb7094282a1c543c70f82029f840b1aecacd9663b93 "$g" \
    680dd5bd277ef256e64170a8062303d5c1704d5c0b686f276ffefe5ecf71de75 "$e" \
    | sha256sum --quiet -c -
build_variant candidate
if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    sed '/fn vote_to_skip(/,/^    }$/ {
        s/for \&player in/for player in/
        s/|\&voter| voter == player/|voter| voter == player/
    }' "$out/candidate.rs" > "$g"
    echo "8567b0b1eda0f893651abf77627e6cccba9c4df581d9e29f85b6032159bd562e  $g" | sha256sum --quiet -c -
    build_variant borrowed

    # Test whether an independent vote helper can be distinguished from an
    # in-body loop. Leave the research driver's shared version in the real tree.
    sed '/Register a vote/,/^    }$/ { /^    }$/ { N; }; d; }
         /if event.message == "-skip"/,+2c\
                if event.message == "-skip" \&\& self.is_server {\
                    if !self.skip_votes.iter().any(|\&id| id == event.entity_id) {\
                        self.skip_votes.push(event.entity_id);\
                    }\
                    for \&player in \&self.players {\
                        if !self.skip_votes.iter().any(|\&voter| voter == player) {\
                            return;\
                        }\
                    }\
                    if self.state == GameState::WaitingForFunctions\
                        \&\& !self.game_name.starts_with("Level")\
                    {\
                        self.setup_and_start_game();\
                    }\
                }' "$out/candidate.rs" > "$g"
    echo "c7d572a4d4ec6251e9e342bad7693aec307de66d350c5e9b997d9029819481eb  $g" | sha256sum --quiet -c -
    build_variant direct
    cp "$out/candidate.rs" "$g"
fi
