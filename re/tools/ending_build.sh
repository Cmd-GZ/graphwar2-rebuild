#!/usr/bin/env bash
# Compare winner branches on the same exported player.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=27bfbde39f135d342278380ca289b4528a5517b7
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
if [[ -n ${ENDING_REVISION:-} ]]; then
    [[ $ENDING_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ENDING_REVISION:$g" > "$out/candidate.rs"
else
    cp "$tools/../../$g" "$out/candidate.rs"
fi
printf '%s  %s\n' \
    5fe82a0734bbac21c06c7e052cffb041bf62bd7befcb0b373769e121ba159b70 "$g" \
    410633d83d2b9fbb76acdcad9dbc01429fba722a7083c9033942e28a1bd5d842 "$out/candidate.rs" \
    | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
build_variant baseline
cp "$out/candidate.rs" "$g"
build_variant candidate
if [[ $role == arm96 ]]; then
    build_variant controlled -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
    # Vary just the EndingGame arm against the baseline.
    "$ref/venv/bin/python" -B - "$out/baseline.rs" <<'PY'
from pathlib import Path
import sys
path=Path(sys.argv[1])
base=path.read_text(encoding='utf-8')
a=base.index('                let (a, b) = self.get_alive_teams();')
b=base.index('            }\n            _ => {}',a)
conditions='''                let (team1, team2) = self.get_alive_teams();
                self.winner = Some(if team1 && !team2 {
                    GraphwarGameResult::Team1
                } else if !team1 && team2 {
                    GraphwarGameResult::Team2
                } else if team1 && team2 && self.turn_limit.is_some() {
                    GraphwarGameResult::Team2
                } else {
                    GraphwarGameResult::Draw
                });
'''
setcase='''                let (team1, team2) = self.get_alive_teams();
                if team1 && !team2 {
                    self.winner = Some(GraphwarGameResult::Team1);
                } else if team2 && !team1 {
                    self.winner = Some(GraphwarGameResult::Team2);
                } else if team1 && team2 && self.turn_limit.is_some() {
                    self.winner = Some(GraphwarGameResult::Team2);
                } else {
                    self.winner = Some(GraphwarGameResult::Draw);
                }
'''
pair='''                let (team1, team2) = self.get_alive_teams();
                self.winner = Some(if team1 == team2 {
                    if team1 && self.turn_limit.is_some() {
                        GraphwarGameResult::Team2
                    } else {
                        GraphwarGameResult::Draw
                    }
                } else if team1 {
                    GraphwarGameResult::Team1
                } else {
                    GraphwarGameResult::Team2
                });
'''
for key,text in (('conditions',conditions),('case',setcase),('pair',pair)):
    path.with_name(key+'.rs').write_text(base[:a]+text+base[b:],encoding='utf-8')
PY
    for variant in conditions case pair; do
        cp "$out/$variant.rs" "$g"
        build_variant "$variant"
    done
    cp "$out/candidate.rs" "$g"
fi
cmp "$out/candidate.rs" "$g"
