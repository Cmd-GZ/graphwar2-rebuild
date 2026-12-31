#!/usr/bin/env bash
# Rebuild the exported host and worker exit controls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=0c4ef9317e1dec793c75c1ed3e63cc0dbc5fda07
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_server.rs
echo "78dc37be9e8c991e6f8179afda22d5496de3c2aa505ed09eceb66423a27a4d35  $g" | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
if [[ $role == arm96 || $role == win96 ]]; then build_variant baseline; fi
if [[ -n ${ROOM_EXIT_REVISION:-} ]]; then
    [[ $ROOM_EXIT_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROOM_EXIT_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "65f295499d5c08002fe2a067bfb08255b06b26e413638399a8d1b5c66f8aee9d  $g" | sha256sum --quiet -c -
cp "$g" "$out/candidate.rs"
build_variant candidate
if [[ $role != arm96 && $role != win96 ]]; then exit 0; fi

# Independently revert the owned message and the declaration order.
"$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
old = (out / "baseline.rs").read_text()
new = (out / "candidate.rs").read_text()
borrowed = '336 - {SERVER_STOP_LOG_MSG}", Utc::now()'
owned = '336 - {}", Utc::now(), SERVER_STOP_LOG_MSG.to_owned()'
assert old.count(borrowed) == new.count(owned) == 1
(out / "borrowed.rs").write_text(new.replace(owned, borrowed))
(out / "earlyname.rs").write_text(old.replace(borrowed, owned))
PY
(
    cd "$out"
    sha256sum --quiet -c - <<'HASHES'
fee71f3a4c1b2472a8217dfeed20227fa2cd67a9cd1662f3ecb1b914ff9adb2e  earlyname.rs
f4c4bf141aaf2e24924cefe1481bd645e1a929a0dfffad7372a2c89831efefde  borrowed.rs
HASHES
)
for case in borrowed earlyname; do
    cp "$out/$case.rs" "$g"
    build_variant "$case"
done
cp "$out/candidate.rs" "$g"
