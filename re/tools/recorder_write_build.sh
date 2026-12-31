#!/usr/bin/env bash
# Compare recorder code before and after restoring the serialization loop.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=6739ca69cfb5c3b380cf6f7cc526d13a8014aae5
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

f=src/graphwar_game_recorder.rs
echo "3dc317ba9407ed21f81c1f143f87d7893dc44f4e25643463343e3b39dd164863  $f" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${RECORDER_WRITE_REVISION:-} ]]; then
    [[ $RECORDER_WRITE_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$RECORDER_WRITE_REVISION:$f" > "$f"
else
    cp "$root/$f" "$f"
fi
echo "b56574f6ff5c95a55f427b99b133f535d947cc08222612b3b5641612b188ada8  $f" | sha256sum --quiet -c -
build_variant candidate
