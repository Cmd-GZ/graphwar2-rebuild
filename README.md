# Graphwar II — Source-Level Reconstruction

A source-code reconstruction of **Graphwar II** (v2.0.60), consisting of the Rust GDExtension core (`src/`) and the Godot 4.7 project (`client/`).

This repository omits the original artwork, fonts, audio and game binaries. For the original presentation, supply your own Graphwar II v2.0.60 package (`Graphwar.pck`, `Graphwar.exe`, `Graphwar.app` or a desktop release ZIP). You can also use a [custom asset pack](client/README.md#custom-asset-packs-gw2-asset-pack-v1) or generated placeholders.

---

## Quick Start (Build & Play)

- **Linux x86_64** (requires Python 3.9+, Rust 1.94+, Cargo, and `cc`; Godot 4.7.2 is fetched automatically if not installed):
  ```bash
  ./build.sh "/path/to/Graphwar.pck" --build-only
  ./build.sh --play
  ```
- **macOS Intel and Apple silicon** (experimental). Use native stable Rust 1.94+, Cargo, Python 3.9+ and the Xcode command line tools.
  ```bash
  ./build.sh "/path/to/Graphwar.app" --build-only
  ./build.sh --play
  ```
- **Windows x64**:
  Double-click `build.cmd` and select your `Graphwar.exe`, `Graphwar.pck`, or official `.zip` archive. Use `play.cmd` for subsequent launches.

For a test build with generated graphics and audio and a local font, run `./build.sh --fill-missing` or `build.cmd --fill-missing`.

See [`client/README.md`](client/README.md) for offline/mirror options, MP4 replay export (`--video-codecs`), custom server ports, and troubleshooting.

> **Local Debug Logger Note:** Matching original v2.0.60 behavior, the game listens on TCP port `46868` (`0.0.0.0:46868`, or an ephemeral fallback port via `--logger-port 0`) and serves recent log entries at `/log` without authentication. Restrict inbound network access on untrusted networks.

---

## Building the Extension

Run the following command from the source root to compile the player library with a local Rust toolchain. It works in both a full checkout and a standalone export.

```sh
cargo build --locked --release --lib -p gw2-rebuild --no-default-features --features player-build
```

A standalone export also supports `cargo build --locked --release --lib` with the same defaults. Add `--features video-codecs` to that shorter command for replay video export. The launchers above prepare assets, install the compiled extension and verify startup in Godot.

For a **fresh standalone export**, the following optional checks use the native Rust toolchain. The first command builds and loads the library. The second builds a separate copy and starts Godot with generated assets. It needs the Cargo downloads from the first step and fontTools 4.69.1. Set `GODOT` to use a local Godot 4.7.2 executable.

```sh
# Linux x86_64 example. Use the Python interpreter with fontTools installed.
python3 -E -s -B -X utf8 build_support/player_ci.py player x86_64-unknown-linux-gnu
python3 -E -s -B -X utf8 build_support/player_ci.py smoke x86_64-unknown-linux-gnu
```

For macOS, use `x86_64-apple-darwin` or `aarch64-apple-darwin` to match the host. On Windows, use `python` and `x86_64-pc-windows-msvc`. The portable GNU toolchain is available through `build.cmd`. These checks skip Python's user site, so install fontTools in a virtual environment and run its interpreter.

---

## Repository Layout

The game source lives in `src/` and `client/`. The [research workspace](re/README.md) contains the evidence, tools and tests used to check the reconstruction. A player-only source export omits that workspace and its documentation links. To create one from a full checkout, run `python3 re/tools/clean_player.py --export ../gw2-player` with a new destination. Use the normal build script there and supply your own resources.

```text
.
├── Cargo.toml / Cargo.lock   Rust workspace & GDExtension crate manifest
├── src/                      Recovered Rust source code (lib.rs + the 82 original modules)
├── client/                   Godot 4.7 project (recovered scenes and view scripts)
├── compat/                   Platform math, thread shutdown and signal handling
├── build_support/            Player build, asset checks and Godot smoke test
├── rsc/MANIFEST.tsv          Asset names, sizes and hashes
├── build.sh / build.cmd      One-click local asset extraction and client builder
├── play.cmd                  Windows launch shortcut for a verified build
└── re/                       Reverse-engineering & verification workspace
    ├── README.md             RE workspace specification, progress metrics & commands
    ├── scaffold/             Non-original test harnesses, C ABI, probes & offline drivers
    ├── fixtures/             Truth fixtures, coverage ledgers & address pin tables
    ├── tools/                Disassembly, Unicorn machine-code oracles & audit scripts
    ├── tests/                Binary-parity and replay acceptance test suite
    ├── examples/             CLI analysis and replay attribution tools
    ├── recovered-src/        Raw text scripts/scenes unpacked from Graphwar.pck
    ├── annotations/          Per-module RE comments archived from master
    └── docs/                 Reverse-engineering documentation & mechanism guides
```

### Architecture Overview

1. **Rust GDExtension (`src/`)**: Implements all 82 original crate modules, including function parsing and Polish-notation evaluation (`math_function`, `function_token`, `polish_notation_converter`), arc-length and RK4 trajectory sampling (`graphwar_shot_calculator`), `1000×600` obstacle bitmasks (`graphwar_obstacle_manager`), genetic and hill-climbing bot evolution (`graphwar_function_evolutionator`, `graphwar_computer_player_manager`), 74-variant JSON wire events (`graphwar_event`), embedded TCP game server and LAN/Broker discovery (`graphwar_game_server`, `graphwar_backend`), and all 12 registered Godot node/control classes (`GraphwarRootNode`, `GraphwarPlane`, `EntityDrawer`, `EffectDrawer`, `AxisDrawer`, `GraphwarSetupControl`, `GraphwarFunctionInput`, `GraphwarButton`, `GraphwarLongPressAnimation`, `GraphwarLanVBox`, `PlayerShowcase`, `GraphwarAdSwitch`).
2. **Godot 4.7 Views (`client/`)**: Uses the original `scenes/main.tscn`, 20 screen and entry `.tscn` scenes, `name_label.tscn`, and 44 responsive layout helper scripts under `client/src/views/*.gd`. All game rules, networking, and screen controllers run in Rust.

---

## Development & Verification

[Native player checks](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/workflows/native.yml) cover public fixture tests, a clean player library and a separate headless launch with synthetic assets on Linux x64, Windows x64 and both Mac architectures. The job summary lists tests that require local data separately. [Build and evidence checks](re/docs/18-build.md) cover the limits of each step.

All reverse-engineering evidence, address mappings, machine-code oracles, and gameplay mechanism manuals live in [`re/`](re/README.md):

- Reverse-engineering overview & verification commands: [`re/README.md`](re/README.md)
- [Acceptance criteria and outstanding work](re/docs/ACCEPTANCE.md)
- Technical documentation index: [`re/docs/INDEX.md`](re/docs/INDEX.md)
- Gameplay mechanism & strategy guide manual: [`re/docs/guide/README.md`](re/docs/guide/README.md)

---

## Notice & Licensing

- **Unofficial Research Project**: This is an independent, non-commercial reverse-engineering project created to study game mechanics and document accurate gameplay behavior. It is not affiliated with, endorsed by, or sponsored by the creator of Graphwar II.
- **Rights & Assets**: *Graphwar II*, its name, artwork, fonts, audio, and original game assets belong to their respective owner(s). Please support the developer by purchasing the official game.
- **License (`UNLICENSED`)**: No open-source, commercial, or redistribution license is granted for this repository.
- **Takedown / Contact**: If you are the copyright holder and have concerns about any material in this repository, please contact the repository maintainer and it will be addressed promptly.
