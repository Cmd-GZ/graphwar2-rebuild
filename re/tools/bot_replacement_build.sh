#!/usr/bin/env bash
# Compare the plain and LLVM diagnostic builds of the same player.
set -euo pipefail
umask 077
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=346843cd0a1774fc736e2e01183aaf162a94d3b2
source "$tools/player_codegen.sh"

build_variant plain
symbol=$(nm --defined-only "$lib" | awk '$2=="t" && $3~/GraphwarFunctionEvolutionator19calculate_functions(17h[0-9a-f]+E)?$/ {print $3}')
[[ $symbol =~ ^(_ZN11gw2_rebuild|_R[A-Za-z_0-9]+_11gw2_rebuild)[A-Za-z_0-9]+$ ]]
build_variant focus "-Cllvm-args=-filter-print-funcs=$symbol" \
    -Cllvm-args=-print-before=early-cse,jump-threading \
    -Cllvm-args=-print-after=inline,early-cse,jump-threading
cmp "$out/plain.so" "$out/focus.so"
(cd "$out"; sha256sum source/src/graphwar_function_evolutionator.rs {plain,focus}.{so,log} > SHA256SUMS)
