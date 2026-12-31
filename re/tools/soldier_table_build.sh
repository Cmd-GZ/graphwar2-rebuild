#!/usr/bin/env bash
# Run the soldier table controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=a085685d61ba5ac1e36b73d5e0d8fe2e0331abdc
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_soldier_manager.rs
echo "32c277729a0c0a4deca2b66158ac78f8cbb620ef446b8af9baa8e3dce65bfae5  $g" | sha256sum --quiet -c -
build_variant baseline
cp "$g" "$out/base.rs"
if [[ -n ${SOLDIER_TABLE_REVISION:-} ]]; then
    [[ $SOLDIER_TABLE_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$SOLDIER_TABLE_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "a1cda662aba657d50eb7b19feeca2fb3835664dedfbf71caf2ba3160671e0e25  $g" | sha256sum --quiet -c -
build_variant candidate

units=(-Ccodegen-units=7)
lower=(-Cllvm-args=-inline-threshold=200)
both=("${units[@]}" "${lower[@]}")
build_variant units "${units[@]}"
build_variant both "${both[@]}"
if [[ $role == arm96 ]]; then
    build_variant lower "${lower[@]}"
    cp "$g" "$out/candidate.rs"
    python3 - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
source = (out / "candidate.rs").read_text()
condition = "entity_id == *owner"
keep = "entity_id != *owner && entity_id != *soldier"
alternatives = {
    "operands": [
        (condition, "*owner == entity_id"),
        (keep, "*owner != entity_id && *soldier != entity_id"),
    ],
    "by_value": [
        ("|soldier, owner|", "|&soldier, owner|"),
        ("entity_id: *soldier", "entity_id: soldier"),
        ("entity_id != *soldier", "entity_id != soldier"),
    ],
    "aliases": [
        (condition, "&entity_id == owner"),
        (keep, "&entity_id != owner && &entity_id != soldier"),
    ],
    "borrow": [
        ("match *event", "match event"),
        (condition, "*entity_id == *owner"),
        (keep, "*entity_id != *owner && *entity_id != *soldier"),
    ],
    "copy": [
        ("for (soldier_id, player_id)", "for (&soldier_id, &player_id)"),
        ("soldier_id: *soldier_id, player_id: *player_id", "soldier_id, player_id"),
    ],
    "skip": [(condition, condition + " && entity_id != *soldier")],
}
for mode, edits in alternatives.items():
    text = source
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError((mode, old))
        text = text.replace(old, new)
    (out / (mode + ".rs")).write_text(text)
PY
    for mode in operands by_value aliases borrow copy skip; do
        cp "$out/$mode.rs" "$g"
        build_variant "$mode" "${both[@]}"
    done
    cp "$out/candidate.rs" "$g"
fi
