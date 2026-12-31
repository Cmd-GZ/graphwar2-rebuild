#!/usr/bin/env bash
# Build matched player libraries before and after restoring PCM interpolation and video dimension checks.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|video99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|video99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=38209e577728e6f7c15cd65326c30c72af66eec5
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
extra=()
if [[ $profile == video99 ]]; then set -- linux99 "$2"; extra=(--video-codecs); fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

audio=src/graphwar_audio_control.rs
video=src/graphwar_video_writer.rs
echo "dd679ba71ecca1f50885b838ce2fa3dc40858e4b6498c9db121023a86ccdfcde  $audio" | sha256sum --quiet -c -
echo "db762cc1a82c6af776a8aab2e29baf276c6dc7e95b4c0d687003a2c51ffa7ad9  $video" | sha256sum --quiet -c -
build_variant baseline "${extra[@]}"
for file in "$audio" "$video"; do
    if [[ -n ${MEDIA_REVISION:-} ]]; then
        [[ $MEDIA_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$MEDIA_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
done
echo "f17c726c16fea5c0ab5b9804fa6325b4f627f4c67c2a24c9d11e3970fe9f71d1  $audio" | sha256sum --quiet -c -
echo "f788e7bd9ec6d418b1ba83cb63589e3cb07bf73bd9028b3b45e428440f3f7bda  $video" | sha256sum --quiet -c -
build_variant candidate "${extra[@]}"
