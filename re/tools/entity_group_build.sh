#!/usr/bin/env bash
# Hold the clean player inputs fixed across the EntityDrawer declaration move.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(linux96v0|linux99)$ ]]; then
    echo "usage: bash $0 {linux96v0|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=a63708dd7f748a518aba748cab0779cc6934474b
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

src=src/entity_drawer.rs
echo "c8f31d4c320b11bf3fb95fed63bfd27109ffca09606c9b1a0219aef8d64108c8  $src" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${ENTITY_GROUP_REVISION:-} ]]; then
    [[ $ENTITY_GROUP_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ENTITY_GROUP_REVISION:$src" > "$src"
else
    cp "$root/$src" "$src"
fi
echo "8706b095fbfab65cff99bcf599396a3a144e7124853a1ef7484b2b89d1927ac2  $src" | sha256sum --quiet -c -
build_variant candidate
