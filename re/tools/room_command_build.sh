#!/usr/bin/env bash
# Rebuild the exported host and the Windows set_name controls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=d4376f85ec22b13a83e0c5e94e2e5a5d8ae86abc
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
source "$tools/player_codegen.sh"
g=src/graphwar_game_server.rs
echo "8411836e0f1b938c48d8af65eef79d452b5f23fc54673a78f28d716404196a33  $g" | sha256sum --quiet -c -
cp "$g" "$out/baseline.rs"
if [[ $role == win96 ]]; then build_variant baseline; fi
if [[ -n ${ROOM_COMMAND_REVISION:-} ]]; then
    [[ $ROOM_COMMAND_REVISION =~ ^[0-9a-f]{40}$ ]]
    git -C "$root" show "$ROOM_COMMAND_REVISION:$g" > "$g"
else
    cp "$tools/../../$g" "$g"
fi
echo "78dc37be9e8c991e6f8179afda22d5496de3c2aa505ed09eceb66423a27a4d35  $g" | sha256sum --quiet -c -
cp "$g" "$out/candidate.rs"
build_variant candidate
if [[ $role != win96 ]]; then exit 0; fi

"$ref/venv/bin/python" -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
src = (out / "baseline.rs").read_text()
join = 'format!("{SERVER_NAME_PREFIX}{name}")'
assert src.count(join) == 1
for case, expr in [
    ("add", "SERVER_NAME_PREFIX.to_owned() + name"),
    ("push", "{ let mut command = SERVER_NAME_PREFIX.to_owned(); command.push_str(name); command }"),
    ("cached", "SERVER_NAME_PREFIX.to_owned() + &self.name"),
    ("interpolated", 'format!("name_{name}")'),
    ("reserved", "{ let mut command = String::with_capacity(5 + name.len()); "
                 "command.push_str(SERVER_NAME_PREFIX); command.push_str(name); command }"),
]:
    (out / (case + ".rs")).write_text(src.replace(join, expr))
needle = "let _ = tx.send(RxTxData("
(out / "indent.rs").write_text((out / "add.rs").read_text().replace(needle, " " + needle))
PY
(cd "$out"; sha256sum --quiet -c - <<'HASHES'
fad69a3474f8a226bf2570d4ad8415cd0fe27542ea8dfed6bd23adfe61232463  add.rs
e0ed76bbc3b7d6e948c2c149520f193d8c901939ea5aa0556393c7d346949636  push.rs
5148206a94221ef15a23be2226aa79b4bb42b72f6f322f505b68b8536296f8e4  cached.rs
b12ff5fff5430e012e91bfb8164cada2a2edf54fe0bb5d14ee3b553874b23ae3  interpolated.rs
70fffac97c766ef50ee6b06879521af00c1ed92302897b97af4f47b6c0897ece  reserved.rs
ae06bf6f30a473ac4fc561490e6e33ee29f4124b4ffe1295501ad64663b374d6  indent.rs
HASHES
)
for case in add push cached interpolated reserved indent; do
    cp "$out/$case.rs" "$g"
    build_variant "$case"
done
cp "$out/candidate.rs" "$g"
