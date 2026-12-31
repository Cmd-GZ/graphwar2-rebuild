#!/usr/bin/env bash
# Run the opening synchronization controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=1c8b955cc69f698b3735c0b2c391b17695417cea
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_state_manager.rs
echo "268ae87a6126004a796d84a6035b06807481d9d03719941d580fbc0c1b0b7fd2  $g" | sha256sum --quiet -c -
build_variant baseline
cp "$g" "$out/base.rs"
if [[ -n ${SYNC_REVISION:-} ]]; then
    [[ $SYNC_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$SYNC_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "d9e81718234f99e02cb358e0c1585017ca076495f09cfb0b7a9bd8e348f60e26  $g" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    cp "$g" "$out/candidate.rs"
    "$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

folder = Path(sys.argv[1])
base = (folder / "base.rs").read_text()
pair = (folder / "candidate.rs").read_text()
a = base.index("    /// Handles a lobby start request")
b = base.index("    /// Updates the room name", a)
c = base.index("    /// Creates a target entity", b)
old = base[a:b]
req = base[a : base.index("    /// Resets entity life", a)]
p = pair.index("    /// Synchronize the room")
new = req + pair[p : pair.index("    /// Creates a target entity", p)]
new = new.replace("the room, reset the board", "the current room, reset the round")


def move(block):
    return base[:a] + base[b:c] + block + base[c:]


positions = pair.index("    pub fn start_game(")
first = pair.index("        self.event_queue.borrow_mut().add_event", positions)
second = pair.index("        self.event_queue.borrow_mut().add_event", first + 1)
idend = pair.index("        let sync_connection_id", positions)
tail = pair.index("        self.skip_votes.clear()", second)
joined = (
    pair[:first]
    + "        {\n            let mut queue = self.event_queue.borrow_mut();\n"
    + "\n".join(
        "    " + x.replace("self.event_queue.borrow_mut()", "queue")
        for x in pair[first:tail].rstrip().splitlines()
    )
    + "\n        }\n\n"
    + pair[tail:]
)
latter = (
    pair[:idend]
    + pair[first:second].replace(
        "connection_id: sync_connection_id",
        "connection_id: crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id()",
    )
    + pair[second:].replace(
        "connection_id: sync_connection_id",
        "connection_id: crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id()",
        1,
    )
)
before = (
    pair[:idend]
    + "        let mut queue = self.event_queue.borrow_mut();\n"
    + pair[idend:first]
    + pair[first:second].replace("self.event_queue.borrow_mut()", "queue")
    + "        drop(queue);\n"
    + pair[second:]
)
p = pair.index("    /// Only a lobby")
r = pair.index("    /// Synchronize the room", p)
j = pair.index("    /// Generate the terrain")
apart = pair[:j] + pair[p:r] + pair[j:p] + pair[r:]
cases = {
    "moved": move(old),
    "flat": base[:a] + new + base[b:],
    "apart": apart,
    "joined": joined,
    "before": before,
    "twice": latter,
}

for name, text in cases.items():
    (folder / (name + ".rs")).write_text(text)
PY
    (cd "$out" && sha256sum --quiet -c - <<'SHA'
be41fc862d588748b334396486860132eceee1d8dddb6bc2e834faa124ac9bbc  moved.rs
c78c4b3143047b6a9aad36608900b2aa19cd27d1cd132d522ed297311c7ff809  flat.rs
080aa398d862ea8f306178e9b1b9d35d3dae7e28b5b7ec75538b90a93b465b55  apart.rs
311cadf96e8dd66c4724d6616d73eda362c16d3b8b59918a6cab465c36cd35a4  joined.rs
8408cc96e2f2c1ee72ed1370a2efde133debbe1971ccaa0cbbff2ab7e1b78e08  before.rs
762ca38f23df6c14371ead509be5e1642f6db1942794ab2c1f85dd81ae218a6c  twice.rs
SHA
    )
    for mode in moved flat apart joined before twice; do
        cp "$out/$mode.rs" "$g"
        build_variant "$mode"
    done
    cp "$out/candidate.rs" "$g"
    seven=(-Ccodegen-units=7)
    both=("${seven[@]}" -Cllvm-args=-inline-threshold=200)
    build_variant both "${both[@]}"

    t=src/graphwar_turn_manager.rs
    c=src/graphwar_module_container.rs
    cp "$t" "$out/turn.rs"
    cp "$c" "$out/registry.rs"
    sed -i -e 's/^    pub fn initialize_turns(/    pub(crate) fn initialize_turns(/' \
        -e 's/^    pub fn initialize_\(players\|soldiers\)_turns/    fn initialize_\1_turns/' "$t"
    grep -q '^    pub(crate) fn initialize_turns(' "$t"
    test "$(grep -c '^    fn initialize_\(players\|soldiers\)_turns(' "$t")" = 2
    sed '/^    pub fn get_module_wk</i\    #[inline(never)]' "$out/registry.rs" > "$c"
    grep -q '^    #\[inline(never)\]' "$c"
    build_variant outline
    build_variant outer7 "${seven[@]}"
    build_variant outer "${both[@]}"

    life=src/graphwar_life_manager.rs
    cp "$life" "$out/life.rs"
    sed -i 's/pub fn get_all_entities(\&self) -> Vec<u32>/pub(crate) fn get_all_entities(\&self) -> Vec<u32>/' "$life"
    grep -Fq 'pub(crate) fn get_all_entities(&self) -> Vec<u32>' "$life"
    build_variant joint "${both[@]}"
    cp "$out/registry.rs" "$c"
    build_variant vis "${both[@]}"
    cp "$out/life.rs" "$life"
    cp "$out/turn.rs" "$t"
    cmp "$out/candidate.rs" "$g"
fi
