#!/usr/bin/env bash
# Build matched player libraries before and after restoring the server bind and error handoff.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=2f33cbeaf68baf1cac77fc0e5912def91ad30f21
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

module=src/graphwar_server_connection_handler.rs
worker=src/graphwar_game_server.rs
echo "f8e6dd3744b3ba826a223033f32201b411a99f9413e105da176e2baf25183784  $module" | sha256sum --quiet -c -
echo "db93586d840a5aeaf053d12e9a77c1db56b4f7311fb6c15890464f6909547bdb  $worker" | sha256sum --quiet -c -
build_variant baseline
for file in "$module" "$worker"; do
    if [[ -n ${SERVER_BIND_REVISION:-} ]]; then
        [[ $SERVER_BIND_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$SERVER_BIND_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
done
echo "bb2c77a50e6719098a4ba141e8c9939154bff001370b7afcdefa8a22103bc1dc  $module" | sha256sum --quiet -c -
echo "952ef13de371df7aa2487e7b03ce630146c9d9f6fd59ea9a92237ae9b3c6d8f7  $worker" | sha256sum --quiet -c -
build_variant candidate
