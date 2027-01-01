#!/usr/bin/env bash
# Hold the clean player inputs fixed across the room list and ad switch changes.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(linux96v0|linux99)$ ]]; then
    echo "usage: bash $0 {linux96v0|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=762d6079352d713d1a5370a595600e40643b2170
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

sha256sum --quiet -c - <<'BASE'
79ca96441ab7924e831b036fe7ab61204c56e9a2ed237a9ac1aec47fa47e0d22  src/graphwar_lan_vbox.rs
7ce83437325642659599ca2f0cd1d8a9e5403e6262b0302334bec0bb98f4de06  src/graphwar_ad_switch.rs
BASE
build_variant baseline
cp src/graphwar_lan_vbox.rs "$out/baseline.rs"
cp src/graphwar_ad_switch.rs "$out/switch.rs"
for src in src/{graphwar_lan_vbox,graphwar_ad_switch}.rs; do
    if [[ -n ${DIRECTORY_GROUP_REVISION:-} ]]; then
        [[ $DIRECTORY_GROUP_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$DIRECTORY_GROUP_REVISION:$src" > "$src"
    else
        cp "$root/$src" "$src"
    fi
done
sha256sum --quiet -c - <<'CANDIDATE'
a3890b05a23deae3ca34874c302fa52b9b15dcfb9d88edeae44fc56a3145d3f0  src/graphwar_lan_vbox.rs
1782f26099cd9231ee034f5c8b717233e38536dff701921f807b895c5d7bbe4c  src/graphwar_ad_switch.rs
CANDIDATE
cp src/graphwar_lan_vbox.rs "$out/candidate.rs"
# For the 1.99 controls keep the original room code and change only the switch.
if [[ $profile == linux99 ]]; then
    switch=src/graphwar_ad_switch.rs
    cp "$switch" "$out/both.rs"
    "$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
old, new = ((out / (name + ".rs")).read_text() for name in ("switch", "both"))
start = '#[cfg(feature = "gdext-bindings")]\n#[godot_api]\n'
stop = '#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]\ninclude!'
for name, text in (("swap", old), ("join", new)):
    first = text.index(start)
    second = text.index(start, first + 1)
    end = text.index(stop, second)
    (out / (name + ".rs")).write_text(text[:first] + text[second:end] + text[first:second] + text[end:])
PY
    cp "$out/baseline.rs" src/graphwar_lan_vbox.rs
    for name in swap join both; do
        cp "$out/$name.rs" "$switch"
        build_variant "$name"
    done
    cp "$out/candidate.rs" src/graphwar_lan_vbox.rs
fi

# Keep expanded text out of the sample. Compare the impl blocks for the two
# macro inputs after cfg has removed both diagnostic accessors.
check_expansion() {
    RUSTC_BOOTSTRAP=gw2_rebuild "$tc/bin/cargo" rustc --locked --offline --release \
        -p gw2-rebuild --lib --no-default-features --features player-build -- \
        -Zunpretty=expanded 2>"$out/$1-expand.log" | "$ref/venv/bin/python" -B -c '
import re, sys
body = re.search(r"^pub mod graphwar_lan_vbox \{\n(.*?)^\}", sys.stdin.read(), re.M | re.S)[1]
if "fn get_show_global" in body or "fn set_show_global" in body:
    raise SystemExit("diagnostic accessor in player expansion")
impl = "impl __godot_GraphwarLanVBox_Funcs {}"
start = body.index("fn update_game_list")
end = body.index("fn __registration_storage")
counts = (body.count(impl), body[start:end].count(impl))
print(sys.argv[1], "empty function impls (total, after update_game_list)", counts)
if counts != {"hidden": (2, 1), "candidate": (1, 0)}[sys.argv[1]]:
    raise SystemExit("unexpected macro expansion")' "$1"
}

# Put the two hidden accessors back where godot_api can see them.
# Only this negative control changes the primary macro's input.
"$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
old, new = ((out / (name + ".rs")).read_text() for name in ("baseline", "candidate"))
first = old.index('    #[cfg(not(feature = "player-build"))]\n    #[func]\n    fn get_show_global')
last = old.index("\n}", first)
cut = new.index("\n}\n", new.index("fn update_game_list"))
Path("src/graphwar_lan_vbox.rs").write_text(new[:cut] + "\n\n" + old[first:last] + new[cut:])
PY
build_variant hidden
cp src/graphwar_lan_vbox.rs "$out/hidden.rs"
cp "$out/candidate.rs" src/graphwar_lan_vbox.rs
build_variant candidate
cp "$out/hidden.rs" src/graphwar_lan_vbox.rs
check_expansion hidden
cp "$out/candidate.rs" src/graphwar_lan_vbox.rs
check_expansion candidate
