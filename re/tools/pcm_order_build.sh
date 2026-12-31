#!/usr/bin/env bash
# Compare PCM load placement using a clean export and one player configuration.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=6f14a8687250005003ab0845235ac64a7e8fa11d
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

audio=src/graphwar_audio_control.rs
echo "f17c726c16fea5c0ab5b9804fa6325b4f627f4c67c2a24c9d11e3970fe9f71d1  $audio" | sha256sum --quiet -c -
build_variant baseline
"$ref/venv/bin/python" -B - "$audio" "$out" <<'PY'
from pathlib import Path
import sys

src, dst = map(Path, sys.argv[1:])
text = src.read_text()
first = "    let s0 = normalize_pcm(samples[idx]);\n"
frac = "    let frac = phase % 1.0;\n"
step = "    let next = (idx + 1) % len;\n"
second = "    let s1 = normalize_pcm(samples[next]);\n"
raw = "    let first = samples[idx];\n"
old = first + frac + step + second
expr = "* s0 + frac * s1 + 0.0"
if text.count(old) != 1 or text.count(expr) != 1:
    raise SystemExit("unexpected PCM expression")
variants = {
    "swapped": frac + first + step + second,
    "split": raw + frac + step
    + "    let (s0, s1) = (normalize_pcm(first), normalize_pcm(samples[next]));\n",
    "direct": raw + frac + step + "    let second = samples[next];\n",
}
for name, code in variants.items():
    value = text.replace(old, code)
    if name == "direct":
        value = value.replace(expr, "* normalize_pcm(first) + frac * normalize_pcm(second) + 0.0")
    (dst / f"{name}.rs").write_text(value)
PY
for role_name in swapped split direct; do
    cp "$out/$role_name.rs" "$audio"
    build_variant "$role_name"
done
if [[ -n ${PCM_ORDER_REVISION:-} ]]; then
    [[ $PCM_ORDER_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$PCM_ORDER_REVISION:$audio" > "$audio"
else
    cp "$root/$audio" "$audio"
fi
echo "23f064c15dcb33952cb3e04a7f28a40255c10c414f3415757bb63b80b8d3d6dd  $audio" | sha256sum --quiet -c -
build_variant candidate
