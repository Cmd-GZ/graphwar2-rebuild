#!/usr/bin/env bash
# Reproduce the screen handle and texture argument changes independently.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96v0|arm99|linux96v0|linux99)$ ]]; then
    echo "usage: bash $0 {arm96v0|arm99|linux96v0|linux99} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=0efc1f052af127e45b09b2ddd851c9c86125bdef
source_layout=player
profile=$1
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == *96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

screen=src/graphwar_player_screen_control.rs
node=src/graphwar_root_node.rs
echo "0a9c9c30a711955406372dc774cdf3a3046280f0caac484000f91bc249b321d8  $screen" | sha256sum --quiet -c -
cp "$screen" "$out/baseline.rs"
build_variant baseline

patch --batch --fuzz=0 -p1 < "$tools/../fixtures/grid_node.patch"
echo "eca6a828c8fa638b6f76af6be7ddf9e68c0fd4bfc8dff7ec58c961fbf5cddc29  $screen" | sha256sum --quiet -c -
cp "$screen" "$out/owner.rs"
build_variant owner

for file in "$screen" "$node"; do
    if [[ -n ${PLAYER_GRID_REVISION:-} ]]; then
        [[ $PLAYER_GRID_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$PLAYER_GRID_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
done
echo "cdac5ec09be7a7393ffd3a89437eb8361c207e7617ba1e0195306096c0bd5ac3  $screen" | sha256sum --quiet -c -
echo "e4e93b60959ef5dbea2aafb5942076de2ddc7b00c683748db929d0fe633c8750  $node" | sha256sum --quiet -c -
cp "$screen" "$out/candidate.rs"
build_variant candidate
if [[ $profile == linux99 ]]; then build_variant video --video-codecs; fi
