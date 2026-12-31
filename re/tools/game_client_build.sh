#!/usr/bin/env bash
# Build matched player libraries before and after restoring the client clock lookups.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=600f328aaa1caa74c459e192d35faa05ff27ad1b
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

module=src/graphwar_game_client.rs
echo "b50d6d389cbfea87ee45fc8dd73d204440d2fc4a9ccda18b87450cdd2fed9f3d  $module" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${GAME_CLIENT_REVISION:-} ]]; then
    [[ $GAME_CLIENT_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$GAME_CLIENT_REVISION:$module" > "$module"
else
    cp "$root/$module" "$module"
fi
echo "4a9079703c53e4c173c3518a3a8c5cee7ae3f7b93c6630cfeda4d8b8c716d5a3  $module" | sha256sum --quiet -c -
build_variant candidate
