#!/usr/bin/env bash
# Compare six module layouts while holding all other player inputs fixed.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=ba41fda7444fb1c954f7fbba9d81bf3e5cb7b952
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

# Path, baseline digest and candidate digest. Check each side before compiling it.
cat > "$out/modules.sha256" <<'MODULES'
src/graphwar_audio_control.rs 23f064c15dcb33952cb3e04a7f28a40255c10c414f3415757bb63b80b8d3d6dd 99c072280db5e530d5b16a2ebb8c3fdac77ae7f98e8e77c364cb52f38d138933
src/graphwar_effect_manager.rs 3a9a23e144a625457d72ebcdade5f93b1dd6d11cf046d3f61dca278ceba64a0a 6986dd15a8da465ea7c3c159728c403dbb3e83677191c9d7e2aa39c550fd7958
src/math_function.rs 55bd5b16a795b9d20264f595fc56eedbf434e90275f819d62355cebacd297317 a432d2906e43535b6713bb242ebdbfc9657bd671c332a21500cd43d42d4df534
src/graphwar_function_manager.rs c7e2bf5138de2543d8519ee4dbc3cdb784276461836df45dfc3ad1924ca63f19 1c4dc5bb407abd9ac0e20584a290d2b40429fefa394e787f8ecafe0c75665fbf
src/graphwar_path_calculator.rs f4015b1b48a98584a999f79f40e9663a7d6380ace55aac264a3b16b70b03a0d2 50f1070293374be0c70069b42a5a67d0e0c308640f697b4bb3f8acaabf49f116
src/player_showcase.rs 920f2cf05c1cb9c56b1919d62e2ca976876a5ea8174118e1faa81daf996424d5 e372ad0813edf2ee16c41ded6977b727994b27a776a92af40d3bd14507356501
MODULES
while read -r file before after; do
    echo "$before  $file" | sha256sum -c --quiet -
done < "$out/modules.sha256"
build_variant baseline

while read -r file before after; do
    if [[ -n ${IMPL_BATCH4_REVISION:-} ]]; then
        [[ $IMPL_BATCH4_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$IMPL_BATCH4_REVISION:$file" > "$file"
    else
        cp "$root/$file" "$file"
    fi
    echo "$after  $file" | sha256sum -c --quiet -
done < "$out/modules.sha256"
build_variant candidate
