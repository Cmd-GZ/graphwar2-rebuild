#!/usr/bin/env bash
# Hold the clean player inputs fixed across the layout clock lifetime experiment.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(linux96v0|linux99)$ ]]; then
    echo "usage: bash $0 {linux96v0|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=0379ea6929903481fa7257bc05fe71f1c2b4f171
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

src=src/entity_drawer.rs
echo "8706b095fbfab65cff99bcf599396a3a144e7124853a1ef7484b2b89d1927ac2  $src" | sha256sum --quiet -c -
cp "$src" "$out/baseline.rs"
build_variant baseline
if [[ -n ${ENTITY_LAYOUT_REVISION:-} ]]; then
    [[ $ENTITY_LAYOUT_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ENTITY_LAYOUT_REVISION:$src" > "$src"
else
    cp "$root/$src" "$src"
fi
echo "41d0b069a320725ef43bd4804a6da0ce5233c4e28168f0decd56d3ff0a30d280  $src" | sha256sum --quiet -c -
cp "$src" "$out/candidate.rs"

# Keep the tick borrow as well as the owning handle until the end of the block.
"$ref/venv/bin/python" -B - "$src" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
p.write_text(p.read_text().replace(
    "let tick = clock.borrow().current_tick();",
    "let clock = clock.borrow();\n            let tick = clock.current_tick();",
))
PY
echo "9fb511f428e15d1e89adb359bd62a5f35f8e6bcbd18f170424db647fe6f5edc1  $src" | sha256sum --quiet -c -
cp "$src" "$out/borrowed.rs"
build_variant borrowed
cp "$out/candidate.rs" "$src"
build_variant candidate
