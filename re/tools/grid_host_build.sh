#!/usr/bin/env bash
# Compare plain and generic player grid methods while holding all other player inputs fixed.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm96v0|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm96v0|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=7a03c8babb3668453b7c14071a89d7525217c1cc
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == *96v0 ]]; then set -- "${profile%v0}" "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == *96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

file=src/graphwar_player_screen_control.rs
echo "d83a2681dbae5e7e0d053467d5db36c4ea41bee7fe55b0dd7b8c3c63a4f0ad1d  $file" | sha256sum -c --quiet -
build_variant baseline

if [[ -n ${GRID_HOST_REVISION:-} ]]; then
    [[ $GRID_HOST_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$GRID_HOST_REVISION:$file" > "$file"
else
    cp "$root/$file" "$file"
fi
echo "0a9c9c30a711955406372dc774cdf3a3046280f0caac484000f91bc249b321d8  $file" | sha256sum -c --quiet -
build_variant candidate
