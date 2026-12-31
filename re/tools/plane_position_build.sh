#!/usr/bin/env bash
# Build matched player libraries before and after restoring the position manager constructor.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=1b60040a146c23d79f79ff84ff21e709a8360178
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

module=src/graphwar_plane_pos_manager.rs
handler=src/graphwar_event_handler.rs
echo "0342174869ee2980391516bd10eb5a07377fb5b3aca5b16d97e24c84592ed714  $module" | sha256sum --quiet -c -
echo "7a2a6b607a0b583f15ccbef615ca74354b644e299a66cf8a604de6f9597e5947  $handler" | sha256sum --quiet -c -
build_variant baseline
for file in "$module" "$handler"; do
    if [[ -n ${PLANE_POSITION_REVISION:-} ]]; then
        [[ $PLANE_POSITION_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$PLANE_POSITION_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
done
echo "43a4cdbbdaac128389aa12ffbb7db6fe4e9e8794454e04c3b7f79f8f47c629c3  $module" | sha256sum --quiet -c -
echo "f4112c3680a365c71f9eed9937700ee90245a37d09fcea223661109d2527174c  $handler" | sha256sum --quiet -c -
build_variant candidate

# Exercise one timing change and one frame layout change on private source copies.
case $profile in
    linux99) contrast=early_key ;;
    win96) contrast=named_ids ;;
    *) exit 0 ;;
esac
cp "$module" "$out/position.rs"
"$ref/venv/bin/python" -B - "$module" "$contrast" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text()
if sys.argv[2] == "early_key":
    old = ".remove(&{ entity_id });"
    new = ".remove(&entity_id);"
else:
    old = ("        for id in self.get_all_positions() {\n"
           "            // Entries can disappear after the snapshot.")
    new = "        let ids = self.get_all_positions();\n        for id in ids {"
if source.count(old) != 1:
    raise ValueError(old)
path.write_text(source.replace(old, new))
PY
build_variant "$contrast"
cp "$out/position.rs" "$module"
