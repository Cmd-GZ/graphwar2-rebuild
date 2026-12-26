# Building and Running the Graphwar II Client

You need either your own copy of **Graphwar II v2.0.60** (`Graphwar.pck`, Windows `Graphwar.exe`, or an official `.zip` archive) **or** a custom **`GW2 Asset Pack v1`** replacement art/font/audio pack (or `--fill-missing` for procedural placeholders). When using an original package, the build script only reads asset data — it never executes `Graphwar.exe`, loads bundled binaries, or modifies your installation directory.

> **Local Debug Logger Note:** Both the original v2.0.60 binary and this reconstruction listen on TCP port `46868` (`0.0.0.0:46868`, falling back to an OS-assigned port if busy or when `--logger-port 0` is passed) and expose `/log` over HTTP without authentication. Restrict inbound access to the game process on untrusted networks.

On Linux, `SIGUSR1` and `SIGUSR2` request a backtrace on stdout. The client prints it on the next frame, so it shows the main loop at that time. A stalled main loop cannot respond until it resumes. See the [signal comparison](../re/docs/06-verification.md#235-linux-诊断信号与回溯).

Run `./build.sh` or `build.cmd` again whenever you update the repository source code. `./build.sh --play` and `play.cmd` launch the last verified build inside `.gw2-build/client/`.

---

## Linux x86_64

Prerequisites: Python 3.9+, Rust 1.94+, Cargo, and `cc` (e.g., `build-essential`). Godot 4.7.2 is downloaded and SHA-512 verified automatically if not already provided via `GODOT` or `--godot`.

```bash
./build.sh "/path/to/Graphwar.pck"
./build.sh --play
```

You can also pass a Windows `Graphwar.exe` or official `.zip` archive instead of `Graphwar.pck`.

---

## Windows x64

1. Clone or extract this repository to a writable directory (a short path such as `D:\gw2` is recommended).
2. Double-click **`build.cmd`** at the repository root and choose your v2.0.60 `Graphwar.exe`, `Graphwar.pck`, or `.zip` archive (or drag-and-drop the file onto `build.cmd`).
3. On first run, an internet connection is required so the script can fetch and verify an isolated Python runtime, portable GNU Rust toolchain (if Rust is not installed), Cargo dependencies, and Godot 4.7.2 without administrator privileges or Visual Studio. Reserve ~4 GB of free disk space for a clean setup.
4. Use **`play.cmd`** for subsequent launches.

Command-line usage:

```bat
build.cmd "D:\Games\Graphwar II\Graphwar.exe"
build.cmd "D:\Downloads\GraphwarII-Win.zip" --build-only
build.cmd --select
build.cmd --offline --build-only
play.cmd
```

### Mirror & Proxy Fallbacks

Downloads automatically fall back to mirrors on timeout or checksum mismatch. You can also control mirror selection explicitly via environment variables:

| Variable | Default (`auto`) | Force Mirror / Proxy | Disable Fallback |
|---|---|---|---|
| `GW2_RUST` | Tries official Rust / crates.io first, then RsProxy, USTC, SJTU | `mirror` (or `rsproxy`, `ustc`, `sjtu`) | `direct` |
| `GW2_GITHUB` | Tries GitHub first, then `gh-proxy.org` (SHA-512 / commit-pinned) | `proxy` | `direct` |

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

The log can include local paths and panic text. The client sends the text over **plain TCP** on startup. A successful write clears the whole file without waiting for an acknowledgement, including anything appended during the upload. See the [startup checks](../re/docs/06-verification.md#236-崩溃报告的启动与发送).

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
python3 re/tools/extract_assets.py --init-pack /path/to/my-starter-pack
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck --export-pack /path/to/gw2-ref-pack
```

Choose an empty directory or a new ZIP path for either command. The starter includes generated pictures and sounds. Supply your own fonts or use `--fill-missing` for local testing. Check the terms for each asset before sharing a pack. Keep exports from the original game private.

Use `python3 re/tools/extract_assets.py --validate-pack /path/to/my-pack` for a quick check of names and file headers. Add `--partial` for an overlay. The full build also imports resources in Godot and checks that the scene loads.

See [`re/docs/22-asset-packs.md`](../re/docs/22-asset-packs.md) for the complete `GW2 Asset Pack v1` format specification and slot catalog.

---

## Cleanup & Developer Workflow

- Delete `.gw2-build/` while the game is closed to remove the generated playable client, cached downloads, and portable build tools. Player profiles, campaign saves, and replays remain untouched in Godot's user data directory.
- For development against `client/` directly, extract assets via `bash client/run.sh assets --pck /path/to/Graphwar.pck` and see [`re/README.md`](../re/README.md) and [`re/docs/18-build.md`](../re/docs/18-build.md).
