#!/usr/bin/env bash
# Build matched player libraries before and after separating the client handshake and reads.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=c82650ef7e6ddbda0c6894b37fd8a4aa2cdf469f
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

module=src/graphwar_client_connection_handler.rs
echo "c586c992edfda1e38c7beb3fe574b30a1837373469e67daa5ac7982e448851d4  $module" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${CLIENT_CONNECTION_REVISION:-} ]]; then
    [[ $CLIENT_CONNECTION_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$CLIENT_CONNECTION_REVISION:$module" > "$module"
else
    cp "$root/$module" "$module"
fi
echo "8e652230227f0d3cd940295af03b227dc53d63adad8c19d0946deb93d0519446  $module" | sha256sum --quiet -c -
build_variant candidate
