#!/usr/bin/env bash
# Run the room publisher controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=8364746a69759c86b473a262fa1ff818eb26a2bd
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_server.rs
echo "c4011fce641cd43c0fc6cd01d2e65ded298bed5461a91f74e298a453ce27c334  $g" | sha256sum --quiet -c -
if [[ -n ${ROOM_REGISTRATION_REVISION:-} ]]; then
    [[ $ROOM_REGISTRATION_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROOM_REGISTRATION_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "1983aa7cd230d8155bcf65c74fdc359ce9c78b4fe0869a791a0c648d92656872  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    "$ref/venv/bin/python" -B - "$g" "$out" <<'PY'
from pathlib import Path
import sys

text = Path(sys.argv[1]).read_text()
out = Path(sys.argv[2])
start = text.index('        let update = {\n')
body = text.index('            Box::new(move |_: &GraphwarEvent| {\n', start)
last = text.index('            })\n        };', body)
end = text.index('        for name in ROOM_INFO_UPDATE_EVENTS', last)
# Keep the box but capture the three outer handles directly.
callback = text[body:last+len('            })')]
lines = [line[4:] for line in callback.splitlines()]
(out/'single.rs').write_text(text[:start]+'        let update = '+'\n'.join(lines).lstrip()+';\n'+text[end:])
# Keep both layers of locals but put the template on the stack.
stack = text[:body]+text[body:last].replace('Box::new(move','move')+text[last:].replace('})','}',1)
(out/'stack.rs').write_text(stack.replace('name, update.clone());','name, Box::new(update.clone()));'))
PY
    echo "fc842b11f6922efb7e48ac749e5916f9e97d4b41224c5fbf9decf131ef4d6e3f  $out/single.rs" | sha256sum --quiet -c -
    echo "0b649c0277dc66a0386375287f23d6a5da13329b2bbec772fe381d58ff47c74d  $out/stack.rs" | sha256sum --quiet -c -
    for sample in single stack; do
        cp "$out/$sample.rs" "$g"
        build_variant "$sample"
    done
    cp "$out/candidate.rs" "$g"
fi
