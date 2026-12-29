#!/usr/bin/env bash
# 客户端的小启动器：负责"资产提取 + 第一次先 import"这两件事，然后按参数跑一种模式。
#
#   bash client/run.sh assets    # 准备客户端资源（支持 --pck 原版直通、--pack 自定义包、--overlay、--fill-missing）
#   bash client/run.sh           # 正常启动（需要显示器 / DISPLAY）
#   bash client/run.sh selftest  # 无显示器自检（条数以 @@SELFTEST_COVERAGE 为准，退出码 0/1）
#   bash client/run.sh dump      # 打印节点树
#   bash client/run.sh shots     # 逐界面截图（需要 Xvfb）
#
# 路径探测（2026-11-26 修）：本仓库在不同机器上出现过两种布局 ——
#   ① `<ws>/<checkout>/`：原版三件套与 Godot 在 checkout **外**的那一层（`<ws>/tools/…`）
#   ② `<ws>/<checkout>/` 且**所有外部件都在 checkout 里**（`<repo>/.reference/godot/…`，本机即此）
# 以前 `ws="$here/../.."` 只认 ①，在 ② 上会把 XDG 目录指到 checkout **外**的只读/不存在位置
# ⇒ `user://` 不可写 ⇒ `selftest` 静默降级成 `missing=78`（2026-11-26 实测：632/7 + 一串 SKIP）。
# XDG 目录默认在 `$repo/.agent-work/client/`。selftest 单独分配本次 user://。
# 仍可用环境变量覆盖：`GODOT=/path/to/godot`、`GW2_WS=/path/to/ws`。
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
parent="$(cd "$repo/.." && pwd)"

first_existing() { for c in "$@"; do [ -n "$c" ] && [ -e "$c" ] && { printf '%s' "$c"; return 0; }; done; return 0; }
ws="${GW2_WS:-$(first_existing "$repo" "$parent")}"
godot="${GODOT:-$(first_existing \
    "$repo/.reference/godot/Godot_v4.7.2-stable_linux.x86_64" \
    "$repo/.gw2-build/tools/Godot_v4.7.2-stable_linux.x86_64/Godot_v4.7.2-stable_linux.x86_64" \
    "$ws/tools/Godot_v4.7.2-stable_linux.x86_64" \
    "$repo/tools/Godot_v4.7.2-stable_linux.x86_64" \
    "$parent/tools/Godot_v4.7.2-stable_linux.x86_64")}"
extract="$repo/build_support/extract_assets.py"
assets="$here/assets"

mode="${1:-gui}"
if [ "$mode" = assets ]; then
    exec python3 "$extract" "${@:2}"
fi

if [ ! -x "${godot:-/nonexistent}" ]; then
    echo "[run.sh] 找不到 Godot 4.7.2 可执行文件；用 GODOT=/path/to/Godot_v4.7.2-stable_linux.x86_64 指定" >&2
    exit 3
fi

# Real saves from a previous run (or the GUI) must never leak into the
# empty-list test. Give selftest its own user:// even when XDG is set.
if [ "$mode" = selftest ]; then
    mkdir -p "$repo/.agent-work/client"
    selftest_data="$(mktemp -d "$repo/.agent-work/client/selftest.XXXXXXXX")"
    trap 'rm -rf -- "$selftest_data"' EXIT
    export XDG_DATA_HOME="$selftest_data"
fi
export XDG_DATA_HOME="${XDG_DATA_HOME:-$repo/.agent-work/client/data}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$repo/.agent-work/client/cache}"
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$repo/.agent-work/client/config}"
mkdir -p "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME"

missing_assets_hint() {
    echo "[run.sh] 本地资源不齐。请在仓库根目录运行：" >&2
    echo "[run.sh]   路线 A（原版）：bash client/run.sh assets --pck /path/to/Graphwar.pck" >&2
    echo "[run.sh]   路线 B（自定义包）：bash client/run.sh assets --pack /path/to/my-pack" >&2
    echo "[run.sh]   占位试跑：bash client/run.sh assets --fill-missing" >&2
    echo "[run.sh] 也可直接运行 ./build.sh 构建独立的试玩目录。" >&2
}

# 图形、音频和设置三者都要通过校验。
assets_ready() {
    [ -f "$assets/MANIFEST.tsv" ] || return 1
    python3 "$extract" --check --out "$assets" >/dev/null 2>&1
}

if [ ! -d "$here/.godot" ]; then
    echo "[run.sh] 首次运行，先让 Godot 扫描资源（生成 .godot/ 与 class 缓存）"
    "$godot" --headless --path "$here" --import || exit $?
fi

case "$mode" in
    gui)
        if ! assets_ready; then missing_assets_hint; exit 4; fi
        exec "$godot" --path "$here"
        ;;
    shots)
        if ! assets_ready; then missing_assets_hint; exit 4; fi
        GODOT="$godot" exec bash "$here/tools/shots.sh" "${2:-$repo/.agent-work/client/shots}"
        ;;
    selftest|dump)
        # 自检在缺资产时**照样跑**，但会显式跳过并报告图标/字体断言（docs/18-build.md §3）。
        if ! assets_ready; then
            echo "[run.sh] 注意：没检测到完整的 client/assets/，图标/字体断言会被显式跳过" >&2
        fi
        if [ "$mode" = "selftest" ]; then
            "$godot" --headless --path "$here" --script res://tools/selftest_runner.gd -- --selftest
            exit "$?"
        fi
        exec "$godot" --headless --path "$here" --script res://tools/selftest_runner.gd -- --dump-tree
        ;;
    *)  echo "unknown mode: $mode (assets|gui|selftest|dump|shots)" >&2; exit 2 ;;
esac
