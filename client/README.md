# Building and Running the Graphwar II Client

Supply your own **Graphwar II v2.0.60** package (`Graphwar.pck`, Windows `Graphwar.exe`, `Graphwar.app`, or an official desktop `.zip` archive) to use the original assets. The build script reads the package without running `Graphwar.exe`, loading bundled libraries, or changing your installation. You can also use a [custom asset pack or generated placeholders](#custom-asset-packs-gw2-asset-pack-v1).

Run the commands below from the source root. `rsc/MANIFEST.tsv` lists the original assets and contains no game media.

> **Local Debug Logger Note:** Both the original v2.0.60 binary and this reconstruction listen on TCP port `46868` (`0.0.0.0:46868`, falling back to an OS-assigned port if busy or when `--logger-port 0` is passed) and expose `/log` over HTTP without authentication. Restrict inbound access to the game process on untrusted networks.

On Linux, `SIGUSR1` and `SIGUSR2` request a backtrace on stdout. The client prints it on the next frame, so it shows the main loop at that time. A stalled main loop cannot respond until it resumes.

Run `./build.sh` or `build.cmd` again whenever you update the repository source code. `./build.sh --play` and `play.cmd` launch the last verified build inside `.gw2-build/client/`.

The player reads audio from `res://sounds/`. The build copies six files from the verified asset cache, imports the five effects and keeps `humm.wav` as a raw file. Rebuild the project when upgrading from a version that loaded audio from `res://assets/sounds/`. Replacing the library alone leaves the old directory layout in place.

---

## Linux x86_64

Prerequisites: Python 3.9+, Rust 1.94+, Cargo, and `cc` (e.g., `build-essential`). Godot 4.7.2 is downloaded and SHA-512 verified automatically if not already provided via `GODOT` or `--godot`.

```bash
./build.sh "/path/to/Graphwar.pck" --build-only
./build.sh --play
```

Omit `--build-only` to launch the game immediately after the checks pass. You can also pass a Windows `Graphwar.exe` or official `.zip` archive instead of `Graphwar.pck`.

---

## macOS on Intel and Apple silicon (experimental)

Install Python 3.9 or later, the Xcode command line tools, Cargo and native stable Rust 1.94 or later. Run the terminal, Python, Rust and Godot on the same architecture. The script selects `x86_64-apple-darwin` or `aarch64-apple-darwin` and builds a single-architecture library. It downloads and verifies the universal Godot 4.7.2 editor. To use a local copy, pass `--godot /Applications/Godot.app`.

```bash
./build.sh "/path/to/Graphwar.app" --build-only
./build.sh --play
```

You can also pass the original Mac ZIP or `Graphwar.app/Contents/Resources/Graphwar.pck`. All desktop hosts check the complete package against one of the two supported inventories. With `--also-dump-rsc`, Mac resources go to `rsc/macos/` and the Linux or Windows resources go to `rsc/`.

## Windows x64

1. Clone or extract this repository to a writable directory (a short path such as `D:\gw2` is recommended).
2. Double-click **`build.cmd`** at the repository root and choose your v2.0.60 `Graphwar.exe`, `Graphwar.pck`, or `.zip` archive (or drag-and-drop the file onto `build.cmd`).
3. A fresh setup needs internet access to download Python, Cargo dependencies, Godot 4.7.2, and a portable GNU Rust toolchain if needed. The portable build requires no administrator privileges or Visual Studio. Reserve ~4 GB of free disk space for a clean setup.
4. Use **`play.cmd`** for subsequent launches.

Command-line usage:

```bat
build.cmd "D:\Games\Graphwar II\Graphwar.exe"
build.cmd "D:\Downloads\GraphwarII-Win.zip" --build-only
build.cmd "D:\Downloads\GraphwarII-Win.zip" --portable --build-only
build.cmd --select
build.cmd --offline --build-only
play.cmd
```

Use `--portable` to build with the pinned Rust 1.99.0 GNU toolchain even if you already have Rust. The script checks the local toolchain on every build. If verification fails, move the reported toolchain directory out of `.gw2-build/tools/` and rerun the command. You can keep the downloads and your saves.

The default portable build uses MinGW math directly. A system toolchain, a Cargo configuration file or custom compiler flags can select the Windows math adapter instead. The portable toolchain does not support `--video-codecs`.

### Mirror & Proxy Fallbacks

Use these settings to choose download sources for a build. The scripts leave your global Rust, Cargo and Git settings unchanged.

| Variable | Default (`auto`) | Force Mirror / Proxy | Disable Fallback |
|---|---|---|---|
| `GW2_RUST` | Tries official Rust / crates.io first, then RsProxy, USTC, SJTU | `mirror` (or `rsproxy`, `ustc`, `sjtu`) | `direct` |
| `GW2_GITHUB` | Tries GitHub first, then `gh-proxy.org` for the affected download | `proxy` | `direct` |

The first build needs the Git revisions of `gdext`, `godot4-prebuilt` and `minimp4.rs` in `Cargo.lock`. If you built an older revision offline, run one build online to refresh the cache. Automatic mode can reuse a mix of direct and proxied checkouts. If Cargo already knows the selected registry under a local name, the script reuses that name for this build.

The launcher checks downloaded archives against pinned hashes. Cargo keeps the versions and checksums in `Cargo.lock`. A Cargo checksum error or a compiler error stops the build. Check the first error before retrying.

---

## Replay Video Export (MP4)

Replay screenshots work out of the box. To enable exporting replay clips and summaries as H.264 `.mp4` files, build with `--video-codecs` (requires a local Rust installation, C/C++ compiler, and `libclang`):

- Linux: `./build.sh --video-codecs`
- Windows: `build.cmd --video-codecs`

---

## Command-Line Game Options

Arguments after `--` are forwarded directly to Graphwar II:

- Linux: `./build.sh --play -- --server-port 35245`
- Windows: `play.cmd -- --server-port=35245`

Supported flags (each option may be specified at most once; invalid or duplicate flags reset all game options to defaults):
- `--help` / `-h`, `--version` / `-V`
- `--server-port <PORT>` — fixed TCP port for hosted rooms and campaign matches
- `--broadcast-port <PORT>` — UDP port for LAN room discovery (default `42968`)
- `--broker-address <ADDR:PORT>` — custom room directory server address
- `--logger-port <PORT>` — preferred HTTP debug logger port
- `--crash-report-address <IP:PORT>` — crash report receiver, used only when uploads are enabled

### Crash reports

The client keeps panic messages in `user://crash_log.txt`. Uploads are off by default, even with an explicit receiver. Set `GW2_CRASH_REPORTS` only for a run in which you intend to send the previous log.

- `direct` requires a valid `--crash-report-address`. A missing or invalid address keeps the file local.
- `global` uses the explicit address if valid. Otherwise it looks up the game directory and sends to its IP on port 42972. An invalid address such as `off` can trigger this lookup.
- Unset the variable to disable sending. Only the two exact lowercase values above enable it.

The log can include local paths and panic text. The client sends the text over **plain TCP** on startup. A successful write clears the whole file without waiting for an acknowledgement, including anything appended during the upload.

---

## Custom Asset Packs (`GW2 Asset Pack v1`)

You can build and run the client with custom replacement art (`.svg`/`.png`/`.webp`), fonts (`.ttf`/`.otf`), and audio (`.mp3`/`.wav`/`.ogg`) without hand-crafting `.ctex` or `.fontdata` files:

```bash
# Build from a custom asset pack directory or .zip
./build.sh /path/to/my-pack.zip
./build.sh --pack /path/to/my-pack --fill-missing

# Layer partial custom art/audio overrides on top of your v2.0.60 package
./build.sh /path/to/Graphwar.pck --overlay /path/to/my-overlay

# Build with zero original assets (procedural SVG/audio placeholders + system font)
./build.sh --fill-missing

# Create a starter pack or export a private reference pack from v2.0.60
python3 build_support/extract_assets.py --init-pack /path/to/my-starter-pack
python3 build_support/extract_assets.py --pck /path/to/Graphwar.pck --export-pack /path/to/gw2-ref-pack
```

Choose an empty directory or a new ZIP path for either command. The starter includes generated pictures and sounds. Supply your own fonts or use `--fill-missing` for local testing. Exporting the original fonts requires Python's `compression.zstd`, the `zstandard` module, or the `zstd` command. Check the terms for each asset before sharing a pack. Keep exports from the original game private.

Use `python3 build_support/extract_assets.py --validate-pack /path/to/my-pack` for a quick check of names and file headers. Add `--partial` for an overlay. The full build also imports resources in Godot and checks that the scene loads.

On Windows, replace `python3` in these commands with `.\.gw2-build\python-3.14.11\python.exe` if `build.cmd` installed the local runtime.

---

## Cleanup

Close the game and remove `.gw2-build/` to clear the generated client, downloads, and portable tools. Godot stores profiles, campaign saves, and replays in its user data directory.

## Developer Workflow

In a full checkout, run `bash client/run.sh assets --pck /path/to/Graphwar.pck` to prepare assets in `client/`. For a standalone player source tree, run `python3 re/tools/clean_player.py --export ../gw2-player` with a new destination. Both trees support `build.cmd` and `./build.sh`.

See [the research workspace](../re/README.md), [developer build instructions](../re/docs/18-build.md), the [signal comparison](../re/docs/06-verification.md#235-linux-诊断信号与回溯), the [startup checks](../re/docs/06-verification.md#236-崩溃报告的启动与发送) and the [format and slot catalog](../re/docs/22-asset-packs.md).
