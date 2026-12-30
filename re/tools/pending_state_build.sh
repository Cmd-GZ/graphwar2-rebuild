#!/usr/bin/env bash
# Compare state selection and pending vector assignments in a clean player export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm(96c?|99b?)|linux(96|99)|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm96c|arm99|arm99b|linux96|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=2ae974c5f699fffb9fb5e4e1c140fdd2c248f4ec
source_layout=player
with_windows=yes
cross_ndk=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
py="$ref/venv/bin/python"
gsm=src/graphwar_game_state_manager.rs
cp "$gsm" "$out/base.rs"
# arm96/arm99b use r27-beta2 and arm96c/arm99 use r27c.
export RUSTFLAGS=-Csymbol-mangling-version=v0
set_case() {
    "$py" -B - "$out/base.rs" "$gsm" "$1" <<'PY'
from pathlib import Path
import sys

src, dest, variant = sys.argv[1:]
text = Path(src).read_text()
assert text.count("        match state {") == 1
assert text.count("    fn send_game_state_info(") == 1
if variant == "combined":
    a = text.index("            GameState::WaitingForFunctions => {", text.index("    pub fn set_state("))
    b = text.index("            GameState::SynchronizingResults => {", a)
    c = text.index("            GameState::EndingGame => {", b)
    assert text[a:b].split(" => ", 1)[1] == text[b:c].split(" => ", 1)[1]
    text = text[:a] + "            GameState::WaitingForFunctions | " + text[b:].lstrip()
elif variant == "delayed":
    line = "                self.pending_fire = turns.borrow().get_current_turn_soldiers();"
    assert text.count(line) == 2
    text = text.replace(line, "                let soldiers = turns.borrow().get_current_turn_soldiers();\n                self.pending_fire = soldiers;")
elif variant == "held":
    line = "                self.pending_fire = turns.borrow().get_current_turn_soldiers();"
    assert text.count(line) == 2
    text = text.replace(line, "                let turn = turns.borrow();\n                self.pending_fire = turn.get_current_turn_soldiers();")
else:
    assert variant in ("argument", "field", "field-outlined", "argument-outlined")
    if variant.startswith("field"):
        text = text.replace("        match state {", "        match self.state {")
    if variant.endswith("-outlined"):
        text = text.replace("    fn send_game_state_info(", "    #[inline(never)]\n    fn send_game_state_info(")
Path(dest).write_text(text)
PY
}
for variant in argument field argument-outlined field-outlined delayed held combined; do
    set_case "$variant"
    build_variant "$variant"
done
for variant in argument field; do
    set_case "$variant"
    build_variant "$variant-single" -Ccodegen-units=1
done
cp "$out/base.rs" "$gsm"
cmp "$out/base.rs" "$gsm"
cd "$root"
"$py" -B "$tools/pending_state_history.py" --matrix "$role" "$out" | tee "$out/trace.log"
