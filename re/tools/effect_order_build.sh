#!/usr/bin/env bash
# Build disposable tag 44 variants. Never switch or edit the caller's checkout.
set -euo pipefail
umask 077
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=1cdfe7a11727605b6cec7f1483c59acfc86154dc
source "$tools/player_codegen.sh"
handler=src/graphwar_remote_event_handler.rs
"$ref/venv/bin/python" -B "$root/re/tools/effect_field_order.py" --variants "$out/variants" --source "$handler"
cmp "$handler" "$out/variants/plain.rs"
for mode in plain order plainpos orderpos field locals; do
    cp "$out/variants/$mode.rs" "$handler"
    build_variant "$mode"
    if [[ $role == arm* ]]; then
        symbol=$(nm "$lib" | awk '$3 ~ /26handle_server_remote_event(17h[0-9a-f]+E)?$/ {print $3}')
        [[ $symbol =~ ^(_ZN11gw2_rebuild|_R[A-Za-z0-9]+_11gw2_rebuild)[A-Za-z_0-9]+$ ]]
        build_variant "trace-$mode" "-Cllvm-args=-filter-print-funcs=$symbol" \
            -Cllvm-args=-print-before=inline,machine-scheduler,postmisched \
            -Cllvm-args=-print-after=inline,aarch64-isel,machine-scheduler,postmisched
        cmp "$out/$mode.so" "$out/trace-$mode.so"
    fi
done
cp "$out/variants/plain.rs" "$handler"
build_variant repeat
cmp "$out/plain.so" "$out/repeat.so"
(cd "$out"; sha256sum variants/*.rs ./*.so ./*.log > SHA256SUMS)
