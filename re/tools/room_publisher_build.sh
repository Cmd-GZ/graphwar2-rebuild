#!/usr/bin/env bash
# Rebuild the exported room publisher and comparison controls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=f37ddfa94bfd5b5b9894a281cd24f026e9bbd2ed
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_server.rs
echo "65f295499d5c08002fe2a067bfb08255b06b26e413638399a8d1b5c66f8aee9d  $g" | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
if [[ $role == arm96 || $role == win96 ]]; then build_variant baseline; fi
if [[ -n ${ROOM_PUBLISHER_REVISION:-} ]]; then
    [[ $ROOM_PUBLISHER_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROOM_PUBLISHER_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "00ba32c6264d49e09da658149ba1ecbb8a61ada0cb824c63ca353dfa3ab8f000  $g" | sha256sum --quiet -c -
cp "$g" "$out/candidate.rs"
build_variant candidate
if [[ $role != arm96 && $role != win96 ]]; then exit 0; fi

# Change only the name copy or the order of the three mode reads.
"$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
new = (out / "candidate.rs").read_text()
direct = ".game_name.to_string()"
axis = "            let axis_mode = mode_manager.borrow().axis_mode;\n"
function = "            let function_mode = mode_manager.borrow().function_mode;\n"
time = "            let time_mode = mode_manager.borrow().time_mode;\n"
assert new.count(direct) == new.count(axis + function + time) == 1
(out / "clone.rs").write_text(new.replace(direct, ".game_name.clone()"))
(out / "slice.rs").write_text(new.replace(direct, ".game_name.as_str().to_owned()"))
(out / "time_first.rs").write_text(new.replace(axis + function + time, time + axis + function))
PY
(
    cd "$out"
    sha256sum --quiet -c - <<'HASHES'
8f6a073ab37fa0dab1472afb065a357120cb844f23eadedcf9098460b8d2f4a9  clone.rs
594b56b1c63b12e096537ffabcb0ef876fe5bab140a83d6c25b6d49baf6026d6  slice.rs
6a01da180118cfeb61d130e5c4ef22d829f73e4867f87c6988b8534300d75f1f  time_first.rs
HASHES
)
for case in clone slice time_first; do
    cp "$out/$case.rs" "$g"
    build_variant "$case"
done
cp "$out/candidate.rs" "$g"
