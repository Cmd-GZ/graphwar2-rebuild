#!/usr/bin/env bash
# Run the setup mode controls on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=beb98586e4bc58762748d634caa45d906f868ed6
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
echo "115147a48bfc66d16a469156d8f219fecc8ceab327716910224f5084bccbec64  src/graphwar_game_state_manager.rs" | sha256sum --quiet -c -
echo "e6fda930bb3b38addb1663ffd5583de69e59062a704ae0ea48f5178516367e52  src/graphwar_mode_manager.rs" | sha256sum --quiet -c -
echo "e631d0187a22cbc95ce979f53183a27d351e0cee51335b04a303f12165bb6b3f  src/graphwar_turn_manager.rs" | sha256sum --quiet -c -
files=(src/graphwar_{game_state,mode,turn}_manager.rs)
build_variant baseline
for f in "${files[@]}"; do
    if [[ -n ${MODES_REVISION:-} ]]; then
        [[ $MODES_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$MODES_REVISION:$f" > "$f"
    else
        cp "$tools/../../$f" "$f"
    fi
done
echo "8d8135a5f719bd0366b2c37205841f0b3ea4a081e470663469ea8af33dcbd9a0  src/graphwar_game_state_manager.rs" | sha256sum --quiet -c -
echo "687b0e519b50d357fe2d5541293f258110e20c0a0ccf397a0e126ceef62a709e  src/graphwar_mode_manager.rs" | sha256sum --quiet -c -
echo "1a6d6c4997e224b319681b4be32eea33ad741bbab0db4ea94e379effb786fe62  src/graphwar_turn_manager.rs" | sha256sum --quiet -c -
build_variant candidate

if [[ $role == arm96 ]]; then
    g=src/graphwar_game_state_manager.rs
    m=src/graphwar_mode_manager.rs
    t=src/graphwar_turn_manager.rs
    mkdir "$out/candidate"
    cp "$g" "$m" "$t" "$out/candidate"
    for f in "$m" "$t"; do
        sed -i '/const fn get_next_.*_mode(/,/^    }$/ {
            s/^        match mode {$/        [/
            s/^            [A-Za-z0-9_]*::[A-Za-z0-9_]* => /            /
            s/^        }$/        ][mode as usize]/
        }' "$f"
    done
    echo "b7f57c19bcbe1118b35291a664471fadd3cbff271eca0eb816178eee21344cfd  src/graphwar_mode_manager.rs" | sha256sum --quiet -c -
    echo "054aae5d610873106b46c8a7abb6792f86a3bb2c9601b890b80b3b35a080f8a5  src/graphwar_turn_manager.rs" | sha256sum --quiet -c -
    build_variant lookup
    cp "$out/candidate/"*.rs src/

    sed -i 's/\(mode\|turn\)_manager\.borrow()\.get_/\1_manager.borrow_mut().get_/g' "$g"
    echo "9f97a670f43365e5b4c2d8e3a191e7baee0d7f138947a95b14a40f41e891d556  src/graphwar_game_state_manager.rs" | sha256sum --quiet -c -
    build_variant mut
    cp "$out/candidate/"*.rs src/

    sed -i '/^        self.lock = lock;$/i\        if self.lock == lock { return; }' "$g"
    echo "1394deb496ba51d1875d64391c93dced058cc1849560d140746f82c327b3308f  src/graphwar_game_state_manager.rs" | sha256sum --quiet -c -
    build_variant same
    cp "$out/candidate/"*.rs src/

    sed -i '/^        self.axis_mode = axis_mode;$/d
        / { axis_mode }));$/a\        self.axis_mode = axis_mode;
    ' "$m"
    echo "5ac160b8ec77f69cd5d6687cfa70ebcac63eab4aff2284ea07822a124b7f7d1d  src/graphwar_mode_manager.rs" | sha256sum --quiet -c -
    build_variant after
    cp "$out/candidate/"*.rs src/

    build_variant unit7 -Ccodegen-units=7
    grep -Fq 'crate-type = ["cdylib", "rlib"]' Cargo.toml
    sed -i 's/\["cdylib", "rlib"\]/["cdylib"]/' Cargo.toml
    build_variant only
    build_variant grouped -Ccodegen-units=7 -Cllvm-args=-inline-threshold=200
fi
