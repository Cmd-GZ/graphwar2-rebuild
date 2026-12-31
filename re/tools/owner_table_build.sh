#!/usr/bin/env bash
# Run the player ownership controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=60cd14ff383f8a755547ae9a55fd1e37615adfd6
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_player_manager.rs
echo "555dd73766c42c1f227053ed4bda87b784df2f1fd8b4ee3ff88fab04998bc269  $g" | sha256sum --quiet -c -
build_variant baseline
cp "$g" "$out/base.rs"
if [[ -n ${OWNER_TABLE_REVISION:-} ]]; then
    [[ $OWNER_TABLE_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$OWNER_TABLE_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "a8369355444087eb181b026b2d66cdb683bcd48e85f347efdb67bf276be62096  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    units=(-Ccodegen-units=7)
    lower=(-Cllvm-args=-inline-threshold=120)
    both=("${units[@]}" "${lower[@]}")
    build_variant units "${units[@]}"
    build_variant lower "${lower[@]}"
    build_variant both "${both[@]}"
    cp "$g" "$out/candidate.rs"
    python3 - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
source = (out / "candidate.rs").read_text()
old = """                        let removed =
                            ge::ConnectionRemovedEvent { connection_id, reason: None };
                        self.event_queue.borrow_mut().add_event(GraphwarEvent::ConnectionRemoved(removed));"""
begin = """                    let players = self.get_players_from_connection(connection_id);
                    if players.is_empty() {"""
alternatives = {
    "key": [("match *event", "match event"), ("remove(&entity_id)", "remove(entity_id)")],
    "value": [
        ("for (player_id, connection_id)", "for (&player_id, &connection_id)"),
        ("player_id: *player_id, connection_id: *connection_id", "player_id, connection_id"),
    ],
    "short": [(begin, "                    if self.get_players_from_connection(connection_id).is_empty() {")],
    "alias": [(begin, begin.replace("let players", "let others").replace("if players", "if others"))],
    "inline": [(old, """                        self.event_queue.borrow_mut().add_event(GraphwarEvent::ConnectionRemoved(
                            ge::ConnectionRemovedEvent { connection_id, reason: None },
                        ));""")],
    "paired": [(old, """                        let removed = GraphwarEvent::ConnectionRemoved(
                            ge::ConnectionRemovedEvent { connection_id, reason: None });
                        self.event_queue.borrow_mut().add_event(removed);""")],
}
for mode, edits in alternatives.items():
    text = source
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError((mode, old))
        text = text.replace(old, new)
    (out / (mode + ".rs")).write_text(text)
PY
    for mode in key value short alias inline paired; do
        cp "$out/$mode.rs" "$g"
        build_variant "$mode" "${both[@]}"
    done
    cp "$out/candidate.rs" "$g"
fi
