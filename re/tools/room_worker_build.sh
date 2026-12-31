#!/usr/bin/env bash
# Rebuild the exported room worker and comparison controls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=0fa2990dbcf83fbfebe449d62fda539829b0dd1d
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_server.rs
echo "00ba32c6264d49e09da658149ba1ecbb8a61ada0cb824c63ca353dfa3ab8f000  $g" | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
if [[ $role == arm96 ]]; then build_variant baseline; fi
if [[ -n ${ROOM_WORKER_REVISION:-} ]]; then
    [[ $ROOM_WORKER_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROOM_WORKER_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "db93586d840a5aeaf053d12e9a77c1db56b4f7311fb6c15890464f6909547bdb  $g" | sha256sum --quiet -c -
cp "$g" "$out/candidate.rs"
build_variant candidate
if [[ $role != arm96 ]]; then exit 0; fi

# Add only the second prefix check to the parent. In a separate control,
# end the second clock borrow before sleeping in the new worker.
"$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
for src, dst, old, new in (
    ("baseline", "prefix",
     "if let Some(new_name) = cmd.strip_prefix(SERVER_NAME_PREFIX) {",
     "if cmd.starts_with(SERVER_NAME_PREFIX) {\n"
     "                    let new_name = cmd.strip_prefix(SERVER_NAME_PREFIX).unwrap();"),
    ("candidate", "early",
     "if let Some(t) = tick_handler.borrow_mut().get_time_to_tick() { sleep(t); }",
     "let remaining = tick_handler.borrow_mut().get_time_to_tick();\n"
     "                if let Some(t) = remaining { sleep(t); }"),
):
    source = (out / (src + ".rs")).read_text()
    if source.count(old) != 1:
        raise SystemExit("unexpected worker source")
    (out / (dst + ".rs")).write_text(source.replace(old, new))
PY
for variant in prefix early; do
    cp "$out/$variant.rs" "$g"
    build_variant "$variant"
done
cp "$out/candidate.rs" "$g"
