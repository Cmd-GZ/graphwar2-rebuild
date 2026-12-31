#!/usr/bin/env bash
# Build matched player libraries before and after restoring weak and team overview lookups.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|arm96c|arm99b|linux96|linux96v0|linux99|win96|win96split)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|arm96c|arm99b|linux96|linux96v0|linux99|win96|win96split} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=d5716a714defcc7be56db1c880c1b33cb5000bd2
source_layout=player
with_windows=yes
cross_ndk=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == win96split ]]; then set -- win96 "$2"; fi
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

module=src/graphwar_module_container.rs
draw=src/graphwar_draw_util.rs
echo "30e01c66a6e922a8b3c3664b0c80b223e37e0d39a6ae22426a60252afe877b0a  $module" | sha256sum --quiet -c -
echo "122ee789f759fe77fccdedd715ea4ebe1efc32059a0dfb070e227f5ec42ea67e  $draw" | sha256sum --quiet -c -
build_variant baseline
if [[ $profile == arm* || $profile == win96split ]]; then cp "$draw" "$out/previous_draw.rs"; fi
update() {
    local file=$1
    if [[ -n ${MODULE_REGISTRY_REVISION:-} ]]; then
        [[ $MODULE_REGISTRY_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$MODULE_REGISTRY_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
}
update "$module"
update "$draw"
echo "7b93d9784a0ac44f40de27457ed36ec87dd9a30779e1007d95832bad029e2e58  $module" | sha256sum --quiet -c -
echo "4c7f875d13a361eb61b37c2fa472b016dfd7a1a6538fbc405b049b829d9c965c  $draw" | sha256sum --quiet -c -
# Cross each change with both source versions before comparing the final pair.
if [[ $profile == arm* || $profile == win96split ]]; then
    cp "$draw" "$out/candidate_draw.rs"
    cp "$out/previous_draw.rs" "$draw"
    build_variant registry_only
    cp "$out/candidate_draw.rs" "$draw"
    git -C "$root" show "$revision:$module" > "$module"
    build_variant draw_only
    update "$module"
fi
build_variant candidate
