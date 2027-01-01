#!/usr/bin/env bash
# Hold all other player sources and dependencies fixed across the type controls.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(linux96v0|linux99|linux96|arm96|arm99|win96)$ ]]; then
    echo "usage: bash $0 {linux96v0|linux99|linux96|arm96|arm99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=26acad6615a153aa61c9af9f5b367a2a7daf656b
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
set -- "${profile%v0}" "$2"
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

# Snapshot once, including when the working tree supplies the candidate.
mkdir -p "$out/inputs/src"
cat > "$out/candidate.sha256" <<'HASHES'
e5e3b3b23fc3f71d0b9c5a59761634e69b5c28434e10eb2e329ee88c5d101c4c  src/graphwar_client_connection_handler.rs
e70078f94026c180f1e72d544539b32a2089e7c6bde478c27c3744500fec182c  src/graphwar_game_client.rs
3b27d2b04f7bd5f7fe57d107e526ec474913450bc587e4f337587ad4e9926769  src/graphwar_game_server.rs
aeefd3270d8c19abb24006de9254357b2501d23d09c56c08c1245194c2871aa2  src/graphwar_remote_event_handler.rs
a4f87921915c5d7a20b4966db4bedca6a787e0b44cc2c8cbe4dea95f916663e9  src/graphwar_server_connection_handler.rs
a8d3aaee0211b7d4b42d5c2309e1cbedb2b75f2e24e962cf99d218e4136632bc  src/graphwar_stream_buffer.rs
89b289f1fe2a0192397d01f1343ad799486b9cb06cdfa82259cf7e443b1560f5  src/server_broker_request_connection.rs
HASHES
while read -r digest path; do
    if [[ -n ${TRANSPORT_REVISION:-} ]]; then
        [[ $TRANSPORT_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$TRANSPORT_REVISION:$path" > "$out/inputs/$path"
    else
        cp "$root/$path" "$out/inputs/$path"
    fi
done < "$out/candidate.sha256"
(cd "$out/inputs" && sha256sum --quiet -c "$out/candidate.sha256")

build_player() {
    build_variant "$1"
    if [[ $profile == linux96v0 || $profile == linux99 ]]; then
        cp "$out/target/release/deps/libgw2_rebuild.rlib" "$out/$1.rlib"
    fi
}

build_player baseline
if [[ $profile == linux96v0 ]]; then
    # A default argument may hide a type in the demangler without changing the impl.
    sed -i 's/struct GraphwarClientConnectionHandler<S: Send>/struct GraphwarClientConnectionHandler<S: Send = TcpStream>/' \
        src/graphwar_client_connection_handler.rs
    build_player default
fi

cp "$out"/inputs/src/*.rs src/
if [[ $profile == linux96v0 || $profile == linux99 ]]; then
    # First keep the listener impl and process_commands generic.
    path=src/graphwar_server_connection_handler.rs
    git -C "$root" show "$revision:$path" > "$path"
    "$ref/venv/bin/python" -B - <<'PY'
from pathlib import Path
path = Path("src/graphwar_game_server.rs")
s = path.read_text()
start = s.index('                #[cfg(feature = "player-build")] self.process_commands')
end = s.index('                #[cfg(not(feature = "player-build"))]\n                let sleep', start)
s = s[:start] + """                self.process_commands::<L>(&inbound, #[cfg(not(feature = "player-build"))] probe.as_deref_mut());

""" + s[end:]
path.write_text(s.replace('process_commands<#[cfg(not(feature = "player-build"))] L:', 'process_commands<L:'))
PY
    echo '01f1ed78b7fd60dc8816d424f528217a9e1737c1f51fe9a6eb2b7dfd65e24dad  src/graphwar_game_server.rs' | sha256sum --quiet -c -
    build_player client
    cp "$out"/inputs/src/*.rs src/
fi

if [[ $profile == linux96v0 ]]; then
    # Keep all source lines fixed when testing the two adapter hints.
    for path in src/graphwar_game_{client,server}.rs; do
        sed -i 's/^    #\[cfg_attr(.*inline(always))\]$//' "$path"
    done
    build_player unhinted
    cp "$out"/inputs/src/*.rs src/
fi
sha256sum --quiet -c "$out/candidate.sha256"
build_player candidate
