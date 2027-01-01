#!/usr/bin/env bash
# Pair each instruction-selection dump with an identical, uninstrumented Android library.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99)$ ]]; then
    echo "usage: bash $0 {arm96|arm99} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=810130f87e463aed53a8841bdc25587e64397e9f
source_layout=player
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
"$RUSTC" -vV
build_variant plain
symbol=$(llvm-nm --defined-only "$lib" | awk '$3 ~ /26GraphwarRemoteEventHandler26handle_server_remote_event(17h[0-9a-f]+E)?$/ {print $3}')
[[ $symbol =~ ^(_ZN11gw2_rebuild|_R[A-Za-z0-9]+_11gw2_rebuild)[A-Za-z_0-9]+$ ]]
build_variant trace "-Cllvm-args=-filter-print-funcs=$symbol" \
    -Cllvm-args=-print-before=aarch64-isel \
    -Cllvm-args=-print-after=codegenprepare,aarch64-isel,aarch64-ldst-opt
cmp "$out/plain.so" "$out/trace.so"
(cd "$out"; sha256sum plain.so trace.so trace.log > SHA256SUMS)
cd "$root"
"$ref/venv/bin/python" -B "$tools/c39_arm64_isel_diag.py" --check --negative \
    --player "$out/plain.so" --isel-log "$out/trace.log"
