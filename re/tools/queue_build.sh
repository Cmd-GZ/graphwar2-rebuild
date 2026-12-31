#!/usr/bin/env bash
# Compare queue predicates and code generation without changing the shipped flags.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|win96|linux96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|win96|linux96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=6124df11d54f18ee4131efb277837bf1d1592789
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
queue=src/graphwar_event_queue.rs
echo "68afce5b3290d1c0ed05bac769cbf8370f4d2d4d2833b9dd380f60392827fd90  $queue" | sha256sum --quiet -c -
cp "$queue" "$out/regular.rs"
build_variant regular
if [[ $role != arm99 ]]; then
    build_variant single -Ccodegen-units=1
    # Same two values at the public boundary. No other flags are exercised.
    sed -e 's/^    buffering: bool,/    buffering: u8,/' \
        -e 's/            buffering: false,/            buffering: 0,/' \
        -e 's/if self.buffering {/if self.buffering == 1 {/' \
        -e 's/self.buffering = buffering;/self.buffering = buffering as u8;/' \
        -e 's/^        self.buffering$/        self.buffering == 1/' "$out/regular.rs" > "$queue"
    echo "0bde5d98421a15828af4c3d5777d490492a4e49d8f873d1726cbf49b0bc237e0  $queue" | sha256sum --quiet -c -
    cp "$queue" "$out/byte.rs"
    build_variant byte
    build_variant byte1 -Ccodegen-units=1
    cp "$out/regular.rs" "$queue"
fi
cmp "$out/regular.rs" "$queue"
