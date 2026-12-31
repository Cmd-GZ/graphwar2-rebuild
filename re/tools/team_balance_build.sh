#!/usr/bin/env bash
# Run the team selection controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=c2c67b7e4866122697262d75cd3b9f5823a8da8f
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_team_manager.rs
echo "29386fb25dc65431c7d4b5a425c1363cd4d3923106be1ffd1b7fc1ea81d775bd  $g" | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
build_variant baseline
if [[ -n ${TEAM_BALANCE_REVISION:-} ]]; then
    [[ $TEAM_BALANCE_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$TEAM_BALANCE_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "f9d46773cf18a27d332f2f6b0f0ffe70244e37591c79551812628ab0aed192c5  $g" | sha256sum --quiet -c -
cp "$g" "$out/candidate.rs"
build_variant candidate

# Bind both fields in the loop pattern, before the queue is borrowed.
sed -i '/for (entity_id, team) in \&data\.teams {/,/^        }/ {
    s/(entity_id, team)/(\&entity_id, \&team)/
    s/entity_id: \*entity_id, team: \*team/entity_id, team/
}' "$g"
echo "62211109fc290dd298708786d1bf97c830b17349a8e55fd9f62c2d2cb75f1f50  $g" | sha256sum --quiet -c -
build_variant early
cp "$out/candidate.rs" "$g"

if [[ $role == arm96 ]]; then
    # Cross output kinds, partition count and inlining threshold independently.
    units=(-Ccodegen-units=7)
    lower=(-Cllvm-args=-inline-threshold=200)
    build_variant unit7 "${units[@]}"
    build_variant rlib200 "${lower[@]}"
    build_variant mixed "${units[@]}" "${lower[@]}"
    grep -Fxq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    cp Cargo.toml "$out/original.toml"
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    grep -Fxq 'crate-type = ["cdylib"]' Cargo.toml
    build_variant only
    build_variant plain7 "${units[@]}"
    build_variant only200 "${lower[@]}"
    build_variant grouped "${units[@]}" "${lower[@]}"
    cp "$out/baseline.rs" "$g"
    build_variant oldgrouped "${units[@]}" "${lower[@]}"
    cp "$out/original.toml" Cargo.toml
elif [[ $role == linux96 ]]; then
    "$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
src = (out / "candidate.rs").read_text()
start = src.index("            match team {")
stop = src.index("        }\n\n        if team1 <= team2", start)
conditional = """            if *team == GraphwarTeam::Team1 {
                team1 += 1;
            } else {
                team2 += 1;
            }
"""
# Keep all following Location lines fixed across both spellings.
prefix = src[:start].replace("\n\n        for team", "\n        for team")
(out / "conditional.rs").write_text(prefix + conditional + src[stop:])
(out / "pairs.rs").write_text(src.replace("team in data.teams.values()", "(_, team) in &data.teams"))
for mode, ty in [("unsigned", "u32"), ("size", "usize")]:
    text = src
    for team in ("team1", "team2"):
        text = text.replace(f"let mut {team} = 0;", f"let mut {team} = 0{ty};")
    (out / (mode + ".rs")).write_text(text)
PY
    echo "9028d060fd94f397d67ecc2262c5b755c79a4d8b3d4f2feea51b0dcd5136ebd2  $out/conditional.rs" | sha256sum --quiet -c -
    echo "f2453c190a22f07cea14de5f7b3d5bb83a305c63af8f0a7e6d351badd7b41501  $out/pairs.rs" | sha256sum --quiet -c -
    echo "b0af6223d047a9647943d8efde48e27a5bf42ba6114f879c8282c8917ec85897  $out/unsigned.rs" | sha256sum --quiet -c -
    echo "7627958f6078c9af61e5946e2b0d4e39410cea12ad646fe3a4eb46115d42184f  $out/size.rs" | sha256sum --quiet -c -
    for mode in conditional pairs unsigned size; do
        cp "$out/$mode.rs" "$g"
        build_variant "$mode"
    done
fi
cp "$out/candidate.rs" "$g"
