#!/usr/bin/env bash
# Exercise the actual replay UI and rendered output with private XDG paths.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
godot="${GODOT:-$repo/.reference/godot/Godot_v4.7.2-stable_linux.x86_64}"
mkdir -p "$repo/.agent-work"
out="$(mktemp -d "$repo/.agent-work/media-check.XXXXXXXX")"
export HOME="$out/home" XDG_DATA_HOME="$out/data" XDG_CONFIG_HOME="$out/config" XDG_CACHE_HOME="$out/cache"
export GW2_BROKER_ADDR=off GW2_CAPTURE_TEST_DIR="$out/pictures"
mkdir -p "$HOME" "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$GW2_CAPTURE_TEST_DIR"
printf 'XDG_PICTURES_DIR="%s"\n' "$GW2_CAPTURE_TEST_DIR" > "$XDG_CONFIG_HOME/user-dirs.dirs"
echo "Isolated media test output $out"
# Keep the original capture dimensions. OpenH264 can skip frames at larger sizes.
bash "$repo/client/tools/xvfb.sh" 640x480 "$godot" --path "${GW2_MEDIA_CLIENT:-$repo/client}" --display-driver x11 --audio-driver Dummy \
    --windowed --resolution 640x480 --rendering-method gl_compatibility --script "$repo/client/tools/media_capture_check.gd"

if [[ "${GW2_TEST_NO_CODECS:-0}" != 1 ]] && command -v ffprobe >/dev/null; then
    # Decode frames. A valid MP4 header or a sample count alone can hide broken data.
    for kind in clip summary; do
        frames=5
        if [[ "$kind" == summary ]]; then frames=90; fi
        file="$GW2_CAPTURE_TEST_DIR/save_$kind.mp4"
        result="$(ffprobe -v error -count_frames \
            -show_entries stream=codec_name,width,height,r_frame_rate,nb_read_frames -of csv=p=0 "$file")"
        if [[ "$result" != "h264,640,480,60/1,$frames" ]]; then
            echo "Unexpected $kind streams: $result" >&2
            exit 1
        fi
        echo "DECODED $kind $result"
    done
fi
