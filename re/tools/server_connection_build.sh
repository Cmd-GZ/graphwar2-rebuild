#!/usr/bin/env bash
# Build matched player libraries before and after splitting the server connection callbacks.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=950286b8b1306c29a0f7e3a0b5b650ed0f921114
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"

module=src/graphwar_server_connection_handler.rs
echo "bfbf6574a5e3e403957e2a0b361bc9427f77e973bbc5ecd669969be12f904dee  $module" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${CONNECTION_REVISION:-} ]]; then
    [[ $CONNECTION_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$CONNECTION_REVISION:$module" > "$module"
else
    cp "$root/$module" "$module"
fi
echo "f8e6dd3744b3ba826a223033f32201b411a99f9413e105da176e2baf25183784  $module" | sha256sum --quiet -c -
build_variant candidate
