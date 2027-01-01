#!/usr/bin/env bash
# Hold the clean player inputs fixed across the controller declaration moves.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(linux96v0|linux99)$ ]]; then
    echo "usage: bash $0 {linux96v0|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=2f21dc8d999c4dc9170a159b384f980feb12141b
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

sha256sum --quiet -c - <<'BASE'
e4e93b60959ef5dbea2aafb5942076de2ddc7b00c683748db929d0fe633c8750  src/graphwar_root_node.rs
aa42a3cb55b8cf16738e4200663783166c06e2b438c0214be6d4f53cfae3a181  src/graphwar_setup_control.rs
acf9d2c6345695368155fe9f94c6a0f0afbf486aec36d33a307de3961f9d076d  src/graphwar_button.rs
BASE
build_variant baseline
for src in src/{graphwar_root_node,graphwar_setup_control,graphwar_button}.rs; do
    if [[ -n ${GODOT_METHOD_REVISION:-} ]]; then
        [[ $GODOT_METHOD_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$GODOT_METHOD_REVISION:$src" > "$src"
    else
        cp "$root/$src" "$src"
    fi
done
sha256sum --quiet -c - <<'CANDIDATE'
330a3b3e498945887c416d4ad1982fe44fdb4e0199b03596bde9e1f98db602de  src/graphwar_root_node.rs
f5fa13abe46195f8fb04fde40fcaa03cf27086f127cf29fe2ddaa96cc321ed31  src/graphwar_setup_control.rs
c1a72836cda48f25da3edaaa36fec907c5994cd97be128d191143cd10a89824b  src/graphwar_button.rs
CANDIDATE
build_variant candidate
