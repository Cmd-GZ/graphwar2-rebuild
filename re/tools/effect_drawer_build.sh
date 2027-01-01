#!/usr/bin/env bash
# Separate the production sampler change from the EffectDrawer impl groups.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm96v0|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm96v0|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=61549191dcb7f9e36a551ae7fa655dc9829639a1
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == *96v0 ]]; then set -- "${profile%v0}" "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == *96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

file=src/effect_drawer.rs
echo "9d6d67aa85313bed2619ed2005a0a5ae9dc0be19422078b25b3075b2b6a1cbaa  $file" | sha256sum -c --quiet -
build_variant baseline

patch --batch --fuzz=0 -p1 < "$tools/../fixtures/effect_uniform.patch"
echo "1229437c609c2106db62f806f098dfdf98136195a5b659f09c27681e5a46d22a  $file" | sha256sum -c --quiet -
build_variant uniform

if [[ -n ${EFFECT_GROUP_REVISION:-} ]]; then
    [[ $EFFECT_GROUP_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$EFFECT_GROUP_REVISION:$file" > "$file"
else
    cp "$root/$file" "$file"
fi
echo "d1ed10f5500348a33b640d738fdbfa9a1ca9fbca332419975217a1a64d505dd5  $file" | sha256sum -c --quiet -
build_variant candidate
