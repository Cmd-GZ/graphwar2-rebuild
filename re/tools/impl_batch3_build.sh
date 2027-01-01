#!/usr/bin/env bash
# Check the third batch of explicit impl-block alignments across twelve modules.
set -euo pipefail
umask 077
if (( $# != 2 )) || [[ ! $1 =~ ^(arm96|arm99|linux96|linux96v0|linux99|win96)$ ]]; then
    echo "usage: bash $0 {arm96|arm99|linux96|linux96v0|linux99|win96} NEW_DIRECTORY" >&2
    exit 2
fi
tools=$(cd "$(dirname "$0")" && pwd -P)
revision=810130f87e463aed53a8841bdc25587e64397e9f
source_layout=player
with_windows=yes
unset CARGO_PROFILE_RELEASE_{LTO,OPT_LEVEL,DEBUG,CODEGEN_UNITS,OVERFLOW_CHECKS,DEBUG_ASSERTIONS}
profile=$1
if [[ $profile == linux96v0 ]]; then set -- linux96 "$2"; fi
source "$tools/player_codegen.sh"
if [[ $profile == linux96v0 ]]; then export RUSTFLAGS=-Csymbol-mangling-version=v0; fi

modules=(
    src/graphwar_campaign_control.rs
    src/graphwar_crash_reporter.rs
    src/graphwar_function_input.rs
    src/graphwar_level_manager.rs
    src/graphwar_mode_manager.rs
    src/graphwar_plane.rs
    src/graphwar_play_screen_control.rs
    src/graphwar_player_screen_control.rs
    src/graphwar_replay_control.rs
    src/graphwar_server_broker_handler.rs
    src/graphwar_shot_calculator.rs
    src/graphwar_texture_loader.rs
)
sha256sum --quiet -c - <<'BEFORE'
e087d7dc57034ea7d629be6b586bda01ab96d4f367a005da6c2901b695a2c54d  src/graphwar_campaign_control.rs
eec37f96edc6838b11eb338a1a07a86953e01f7e937a527d5c7885b4a23b4fce  src/graphwar_crash_reporter.rs
65c3f4348673a04a85803257e674569632569809d41fbc18db90d101f28502ed  src/graphwar_function_input.rs
dfcdc0ef0ae8dc84b3a6768fad527ac135e038356038abe60f572ae7f80e03ba  src/graphwar_level_manager.rs
687b0e519b50d357fe2d5541293f258110e20c0a0ccf397a0e126ceef62a709e  src/graphwar_mode_manager.rs
e8e07376dcbaa4a42a1a9ce6ee92a8997d631b2de4babcd6936e8491e3fdc631  src/graphwar_plane.rs
63142017b1d1c9250e014219d7bc5aea79e0e565d4fe66e77bb4feab9e81d9c3  src/graphwar_play_screen_control.rs
8a4eee4aea7435d305bd0daadfb46149fbb95a8126e3909a34490354753f6f14  src/graphwar_player_screen_control.rs
d711c85ecd6801c020198953a201c30817d0098060fb42cbfc4be7807452b85e  src/graphwar_replay_control.rs
13a8fe395237cbab7f65cee8bb979def42d6dd0831924b4bb9324061c6307d96  src/graphwar_server_broker_handler.rs
90708342888bf47ca9585834a766a65b0b0b553ac4fd204e8ebc135fc516be32  src/graphwar_shot_calculator.rs
d966541a20862c351e719d5e3157eb94f0edb679a6be1a1a5c13a145b067f792  src/graphwar_texture_loader.rs
BEFORE
build_variant baseline
for f in "${modules[@]}"; do
    if [[ -n ${IMPL_BATCH3_REVISION:-} ]]; then
        [[ $IMPL_BATCH3_REVISION =~ ^[0-9a-f]{40}$ ]]
        git -C "$root" show "$IMPL_BATCH3_REVISION:$f" > "$f"
    else
        cp "$root/$f" "$f"
    fi
done
sha256sum --quiet -c - <<'AFTER'
c1ed9553095b89287ac1448b678f91e3978c0204759db0a045c3c61caeb93037  src/graphwar_campaign_control.rs
eb6e5a1b79df6d0fe9572fe4a73ffdc316f779c80d7e7e40c7462e85565d3c56  src/graphwar_crash_reporter.rs
96ff4167f68d9a78379eaaaac6bb9fe048e8ec37823e803d6adfa451e4797a43  src/graphwar_function_input.rs
4a7da49bad4ee11b2c20a00c7375515117f71d26545b33b52bc2ecc9d97e315a  src/graphwar_level_manager.rs
465ab06034a1025d96212ccdd0c48a64aa7b11d6119c8ad1e1cc95d79ff139ec  src/graphwar_mode_manager.rs
2258223742b3f655d8390d17f8af5804e966e582210c75537799ca768b297923  src/graphwar_plane.rs
cf3365ec8abe4cd11b957b06d5ac66f064b769cb94ea932d3ae73fabc5b3663e  src/graphwar_play_screen_control.rs
d83a2681dbae5e7e0d053467d5db36c4ea41bee7fe55b0dd7b8c3c63a4f0ad1d  src/graphwar_player_screen_control.rs
124f9978cecb9fdfcf497b37305aea8f40a1f0308552e23e52e0eee983d92fc1  src/graphwar_replay_control.rs
4421d165dd136654155a11943e7149b407cbd5263a99dea17999a83efdeaa995  src/graphwar_server_broker_handler.rs
393ce9bf09f37fca9335134d1b95084f1618d4921ac27b7f2526e9a29bd7721a  src/graphwar_shot_calculator.rs
eb6bb1104a4b6b41731f57a0284d73007dd0f149cc7c665d89290e56a52d8855  src/graphwar_texture_loader.rs
AFTER
build_variant candidate
