#!/usr/bin/env bash
# Cross-check the five room list boundaries in a disposable standalone export.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm|linux|win)96$ ]]; then
    echo "usage: bash $0 {arm96|linux96|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=6cda56e720bbf3109665563f0632a2cc8940068f
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
py="$ref/venv/bin/python"
list=graphwar_ban_list.rs
handler=graphwar_server_connection_handler.rs
# Pin the candidate file pair separately from the unchanged player tree.
(
    cd "$tools/../../src"
    printf '%s  %s\n' \
        c1f86bbf1ac867b3335ca72d4f1695ed92f59d571b8fe008794283963bab3c41 "$list" \
        bf7eec9cc4f9ff08d71e06ea04a6a93bdd1bee8f69f2e90877f2ee88c50af859 "$handler" \
        | sha256sum --quiet -c -
)

args=()
run() {
    local variant=$1 test=$2
    shift 2
    build_variant "$variant" "$@"
    args+=("$test" "$out/$variant.$ext")
}
pair() {
    run "$1" --player -Csymbol-mangling-version=v0
    run "$1-legacy" --player
}
pair baseline
cp "$tools/../../src/$list" "$tools/../../src/$handler" src/
pair candidate
# Vary only source copies under the new export. Omit all five hints.
sed -i '/^    #\[inline\]$/d' "src/$list"
pair plain
run single --split-seeds -Ccodegen-units=1
sed -i 's/pub(crate) fn/pub fn/g' "src/$list"
run public --player -Csymbol-mangling-version=v0
if [[ $role != win96 ]]; then
    cp "$tools/../../src/$list" "src/$list"
    sed -i '/^    #\[inline\]$/ { N; /fn \(register_connection\|ban_ip\)/!s/^.*\n//; }' "src/$list"
    run two-hints --player -Csymbol-mangling-version=v0
fi
if [[ $role != linux96 ]]; then
    cp "$tools/../../src/$list" "src/$list"
    sed -i '/^    #\[inline\]$/d; s/ip: BanTarget/ip: \&BanTarget/g; s/insert(ip)/insert(*ip)/; s/insert(connection_id, ip)/insert(connection_id, *ip)/' "src/$list"
    sed -i 's/register_connection(id, address.ip())/register_connection(id, \&address.ip())/; s/ban_ip(ip)/ban_ip(\&ip)/' "src/$handler"
    run references --player -Csymbol-mangling-version=v0
fi
cp "$tools/../../src/$handler" "src/$handler"
if [[ $role == arm96 ]]; then
    cp "$tools/../../src/$list" "src/$list"
    sed -i '/^    #\[inline\]$/d' "src/$list"
    sed -i '/let player = list.borrow().get_connection_ip/,+1c\
        let (player, leader) = (\
            list.borrow().get_connection_ip(*player_connection_id),\
            list.borrow().get_connection_ip(*leader_connection_id),\
        );' "src/$handler"
    build_variant tuple -Csymbol-mangling-version=v0
    cp "$tools/../../src/$handler" "src/$handler"
fi
cp "$tools/../../src/$list" "src/$list"
cd "$root"
"$py" -B "$tools/ban_list_history.py" --check "${args[@]}" | tee "$out/trace.log"
if [[ $role == arm96 ]]; then
    if "$py" -B "$tools/ban_list_history.py" --check --player "$out/tuple.so" >"$out/tuple.trace" 2>&1; then
        echo "simultaneous loans were not detected" >&2
        exit 1
    fi
    grep -Fx "ValueError: ('borrow sequence', 0, [1, 2, 0])" "$out/tuple.trace"
fi
