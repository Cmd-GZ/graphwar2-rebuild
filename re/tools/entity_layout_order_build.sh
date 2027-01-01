#!/usr/bin/env bash
# Compare the same four layout reads across body, name and placement controls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(linux96v0|linux99|win96|arm96)$ ]]; then
    echo "usage: bash $0 {linux96v0|linux99|win96|arm96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=a035a017326665ec1fc3281abbfb121fc7ec8248
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

src=src/entity_drawer.rs
cp "$src" "$out/baseline.rs"
"$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
from textwrap import dedent, indent
import sys

out = Path(sys.argv[1])
s = (out / 'baseline.rs').read_text()
start = "            let positions = client.get_module::<GraphwarPlanePosManager>();"
stop = "            Self::remove_labels_from_hashmap(&mut self.name_labels, &positions);\n"
use = "            use crate::graphwar_tick_handler::GraphwarTickHandler;\n\n"
body = s[s.index(start):s.index(stop, s.index(start)) + len(stop)]
signature = """    fn layout_live_entities(
        &mut self,
        client: &GraphwarGameClient,
        loader: &GraphwarTextureLoader,
        show_names: bool,
    ) {
        use crate::graphwar_tick_handler::GraphwarTickHandler;

"""
method = signature + indent(dedent(body), " " * 8).replace(
    "Some((client, &loader))", "Some((client, loader))"
) + "    }\n\n"
call = "            self.layout_live_entities(client, &loader, show_names);\n"
s = s.replace(use, "")
for role, anchor in (
    ("candidate", "    fn remove_sprites_from_hashmap("),
    ("late", "    fn draw_rings(&mut self, client: &GraphwarGameClient) {"),
):
    variant = s.replace(body, call).replace(anchor, method + anchor)
    (out / f"{role}.rs").write_text(variant)
    if role == "candidate":
        (out / "short.rs").write_text(variant.replace("layout_live_entities", "update_entities"))
local = method.replace("&mut self,", "drawer: &mut EntityDrawer,")
local = local.replace("self.", "drawer.").replace("Self::", "EntityDrawer::")
nested = indent(local, " " * 8) + call.replace("self.layout_live_entities(", "layout_live_entities(self, ")
(out / "nested.rs").write_text(s.replace(body, nested))
PY
(cd "$out" && sha256sum --quiet -c - <<'SUMS'
41d0b069a320725ef43bd4804a6da0ce5233c4e28168f0decd56d3ff0a30d280  baseline.rs
4460c5bdce910415d4194e42450ba0a173df016490ec25e891a4ded4c68c3e3a  candidate.rs
49539c61a87d26d98e59252f196527885e705f3a81ed66e7919effd4c9b3ae11  late.rs
3dc9b8cf79f21fe69a01a9b1c86df145d3e99ce7c10eb690838449fd2387b3a9  nested.rs
dd8885a161931cb60b63b4c393952f8a5ea96f839c8d6cd727a3248b79cbeecb  short.rs
SUMS
)
for name in baseline short candidate nested late; do
    cp "$out/$name.rs" "$src"
    build_variant "$name"
done
cp "$out/short.rs" "$src"
