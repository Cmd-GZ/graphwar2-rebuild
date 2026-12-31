#!/usr/bin/env bash
# Compare the same player export before and after separating request and broadcast handlers.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=22b9651197a955498fd947a960c1b991acc992ac
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"

remote=src/graphwar_remote_event_handler.rs
server=src/graphwar_server_connection_handler.rs
echo "ab4cdf3e85a42bbbc699b2aa52f22a21269560cc7f33e7230e94b80d2793be5c  $remote" | sha256sum --quiet -c -
echo "bf7eec9cc4f9ff08d71e06ea04a6a93bdd1bee8f69f2e90877f2ee88c50af859  $server" | sha256sum --quiet -c -
build_variant baseline
for module in "$remote" "$server"; do
    if [[ -n ${REMOTE_REVISION:-} ]]; then
        [[ $REMOTE_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$REMOTE_REVISION:$module" > "$module"
    else
        cp "$root/$module" "$module"
    fi
done
echo "ccf283dba6458cee8789b0f745d4fe912899feec83c20b1a99dce8f668956718  $remote" | sha256sum --quiet -c -
echo "bfbf6574a5e3e403957e2a0b361bc9427f77e973bbc5ecd669969be12f904dee  $server" | sha256sum --quiet -c -
build_variant candidate
