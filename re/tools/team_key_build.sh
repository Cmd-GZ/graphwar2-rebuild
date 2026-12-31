#!/usr/bin/env bash
# Compare the team key layout on a clean export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=7a00cf5664200427f5a4e3c58579d746665bdeb8
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_team_manager.rs
echo "eb4b574a954353318c424e146888de42697e6a2286728ab39fcff04f97f3671e  $g" | sha256sum --quiet -c -
build_variant baseline
if [[ -n ${TEAM_KEY_REVISION:-} ]]; then
    [[ $TEAM_KEY_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$TEAM_KEY_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "29386fb25dc65431c7d4b5a425c1363cd4d3923106be1ffd1b7fc1ea81d775bd  $g" | sha256sum --quiet -c -
build_variant candidate
