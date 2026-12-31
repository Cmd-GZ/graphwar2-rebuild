#!/usr/bin/env bash
# Run the room reader controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=6e17ca465e87731a49343e78eef1298dc608333b
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_server.rs
echo "1983aa7cd230d8155bcf65c74fdc359ce9c78b4fe0869a791a0c648d92656872  $g" | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
build_variant baseline
if [[ -n ${ROOM_READER_REVISION:-} ]]; then
    [[ $ROOM_READER_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROOM_READER_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "8411836e0f1b938c48d8af65eef79d452b5f23fc54673a78f28d716404196a33  $g" | sha256sum --quiet -c -
cp "$g" "$out/candidate.rs"
build_variant candidate

# Keep the messages and source lines, but interpolate both prefixes as values.
sed -i 's|^/// Thread label when .*|pub const SERVER_BIND_FAILED_PREFIX: \&str = "Server failed to bind: ";|
        s|^/// Failure to start the worker .*|pub const THREAD_NAME_PREFIX: \&str = "room-";|
        s|format!("room-{n}")|format!("{THREAD_NAME_PREFIX}{n}")|
        s|format!("Server failed to bind: {err}")|format!("{SERVER_BIND_FAILED_PREFIX}{err}")|' "$g"
echo "9297fc1721512cbc64d78048567496062b80db731ec04ca7404ce7e2c1bac126  $g" | sha256sum --quiet -c -
build_variant interpolated
cp "$out/candidate.rs" "$g"

if [[ $role == win96 ]]; then
    "$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
src = (out / "candidate.rs").read_text()
head = "        let mut room_info_updated ="
tail = "        self.room_info.lock().unwrap().clone()"
guard = "        let info = self.room_info.lock().unwrap();\n"
named = src.replace(tail, guard + "        info.clone()")
eager = src.replace(tail, guard + """        let result = info.clone();
        drop(room_info_updated);
        drop(info);
        result""")
deferred = named.replace(head, "        let info;\n" + head).replace(guard, guard.replace("let ", ""))
for mode, text in [
    ("named", named),
    ("eager", eager),
    ("deferred", deferred),
    ("other", src.replace("room_info_updated", "game_info_updated")),
]:
    (out / (mode + ".rs")).write_text(text)
PY
    echo "9857f6611b686b8c60199fc4c0b110e9493bee0fb59db51663a8c24e3f236157  $out/named.rs" | sha256sum --quiet -c -
    echo "98752f3bf2e2f1537f807e1923741abe8dacf62747005388e6e35f88bc89e3a3  $out/eager.rs" | sha256sum --quiet -c -
    echo "cd55f108344270dc5085dd8ca269fdff7172652a97cc4de7b54e7fc21fac6c4f  $out/deferred.rs" | sha256sum --quiet -c -
    echo "399c98e6c036abadba2877bbdbb9b8ed80dd9c1dbdb0a9dacbd98957903bf501  $out/other.rs" | sha256sum --quiet -c -
    for mode in named eager deferred other; do
        cp "$out/$mode.rs" "$g"
        build_variant "$mode"
    done
    cp "$out/candidate.rs" "$g"
fi
