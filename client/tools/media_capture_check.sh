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
xvfb-run -a "$godot" --path "$repo/client" --display-driver x11 --audio-driver Dummy \
    --resolution 960x640 --rendering-method gl_compatibility --script res://tools/media_capture_check.gd
