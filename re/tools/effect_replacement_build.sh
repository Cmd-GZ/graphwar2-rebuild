#!/usr/bin/env bash
# Compare the same player export before and after the two manager changes.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=067f2754f9012ecb990ef6c7878b48b8c6c76817
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"

fx=src/graphwar_effect_manager.rs
entity=src/graphwar_entity_effect_manager.rs
echo "a4188763e86c9763799d37ed248c6f0cd86f8a8da39fd6a2d526dcee3c6beec6  $fx" | sha256sum --quiet -c -
echo "680dd5bd277ef256e64170a8062303d5c1704d5c0b686f276ffefe5ecf71de75  $entity" | sha256sum --quiet -c -
build_variant baseline
for module in "$fx" "$entity"; do
    if [[ -n ${EFFECT_REVISION:-} ]]; then
        [[ $EFFECT_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$EFFECT_REVISION:$module" > "$module"
    else
        cp "$root/$module" "$module"
    fi
done
echo "3a9a23e144a625457d72ebcdade5f93b1dd6d11cf046d3f61dca278ceba64a0a  $fx" | sha256sum --quiet -c -
echo "a58c8a603a141e834d946d153a7afa86454be0fd4f59842e7431a1ff84671249  $entity" | sha256sum --quiet -c -
build_variant candidate
