#!/usr/bin/env bash
# Run the two independent removals and the room departure on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=f413a4d3cee2dfff01c91a26f27f536ba7d32dae
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "a3912d37d0967bc261784fb7094282a1c543c70f82029f840b1aecacd9663b93  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${DEPARTURE_REVISION:-} ]]; then
    [[ $DEPARTURE_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$DEPARTURE_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "162b56a62a90933c6479e8e33b811b9775c83333f61299eb2b09cb85bda96f3d  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    build_variant units7 -Ccodegen-units=7
    p=src/graphwar_player_manager.rs
    cp "$p" "$out/players.rs"
    sed 's/values().copied().min()/values().min().copied()/' "$out/players.rs" > "$p"
    echo "00720418b5ea7f7508dc47d9318d48b84b886803061833af6370d6f687b9eb71  $p" | sha256sum --quiet -c -
    build_variant minref
    cp "$out/players.rs" "$p"
    # Borrow the payload instead of copying the connection ID in the pattern.
    sed '/pub fn handle_connection_removed_event(/,/^    }$/ {
        s/match \*event {/match event {/
        s/ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id, \.\. })/ConnectionRemoved(event)/
        s/\bconnection_id\b/event.connection_id/g
    }' "$out/candidate.rs" > "$g"
    echo "fce5c757f24980aa8b9bbb42a8fe48a9804f1846f24f241e9c51092f2ada6b93  $g" | sha256sum --quiet -c -
    build_variant message

    # Inline the owner loop with and without its own drop scope.
    for variant in scope lifetime; do
        "$ref/venv/bin/python" -B - "$out/candidate.rs" "$variant" <<'PY' > "$g"
from pathlib import Path
from sys import argv
from textwrap import indent

s = Path(argv[1]).read_text()
i = s.index("\n    fn remove_players_from_connection(")
j = s.index("\n    }", i)
body = s[s.index("\n", i+1)+1:j]
s = s[:i]+s[j+len("\n    }\n"):]
if argv[2] == "scope":
    body = "        {\n"+indent(body,"    ")+"\n        }"
print(s.replace("                self.remove_players_from_connection(connection_id);",
                indent(body, "        ")), end="")
PY
        if [[ $variant == scope ]]; then
            expected=db11d72403a94cb20b8b921bb47be6ec6206d3119fc5925770156a6ac56fbaf2
        else
            expected=0fd869326204688bbfaeb1634199021442512c842d8249a37c217388a9572418
        fi
        echo "$expected  $g" | sha256sum --quiet -c -
        build_variant "$variant"
    done
    cp "$out/candidate.rs" "$g"
fi
