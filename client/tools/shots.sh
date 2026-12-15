#!/usr/bin/env bash
# 逐界面截图（Xvfb）。默认跟随桌面配置，兼容性对照可设置 GW2_SHOTS_METHOD=gl_compatibility。
#
#   bash client/tools/shots.sh [输出目录]
#
# 截图含本机解包的资源，默认输出到不入库的 .agent-work。
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
client="$(dirname "$here")"
ws="$(cd "$client/.." && pwd)"
out="${1:-$ws/.agent-work/client/shots}"
godot="${GODOT:-$ws/.reference/godot/Godot_v4.7.2-stable_linux.x86_64}"

export XDG_DATA_HOME="${XDG_DATA_HOME:-$ws/.agent-work/client/data}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$ws/.agent-work/client/cache}"
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$ws/.agent-work/client/config}"

mkdir -p "$out"
renderer=()
if [[ -n "${GW2_SHOTS_METHOD:-}" ]]; then
    renderer=(--rendering-method "$GW2_SHOTS_METHOD")
fi
# 原版 MarginContainer 按显示器安全区域收缩内容，窗口和虚拟屏幕必须同时设定。
xvfb-run -a -s "-screen 0 1280x720x24" "$godot" --path "$client" --display-driver x11 "${renderer[@]}" --audio-driver Dummy --resolution 1280x720 \
    --script res://tools/selftest_runner.gd -- --shots="$(cd "$out" && pwd)" 2>&1 | grep -v "^$" | tail -20
echo "screenshots in $out"
