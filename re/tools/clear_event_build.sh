#!/usr/bin/env bash
# Isolate by-value moves in each direction of the remote event dispatcher.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=58993c825ba68b8af7cd5c236ddad4d9d367c410
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

handler=src/graphwar_remote_event_handler.rs
echo "ccf283dba6458cee8789b0f745d4fe912899feec83c20b1a99dce8f668956718  $handler" | sha256sum --quiet -c -
build_variant baseline
sed -i 's/GraphwarEvent::ClearObstacles(_)/GraphwarEvent::ClearObstacles(_event)/' "$handler"
echo "93471d854f7484e55fe0781d719389e9a14fc01c60a16913f600ab31aa81eefe  $handler" | sha256sum --quiet -c -
build_variant down
if [[ -n ${CLEAR_EVENT_REVISION:-} ]]; then
    [[ $CLEAR_EVENT_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$CLEAR_EVENT_REVISION:$handler" >"$handler"
else
    cp "$root/$handler" "$handler"
fi
echo "fb1b41b269c6218abb1d48ea8969970dcbccbbebf50dd96132963cde7397e52e  $handler" | sha256sum --quiet -c -
sed -i 's/GraphwarEvent::ClearObstacles(_event)/GraphwarEvent::ClearObstacles(_)/' "$handler"
echo "8f987c812fb8341da761da343c9a525b4028bb8482cb2b0dad7284fe3eeacd00  $handler" | sha256sum --quiet -c -
build_variant up
sed -i 's/GraphwarEvent::ClearObstacles(_)/GraphwarEvent::ClearObstacles(_event)/' "$handler"
echo "fb1b41b269c6218abb1d48ea8969970dcbccbbebf50dd96132963cde7397e52e  $handler" | sha256sum --quiet -c -
build_variant candidate
