# Building and Running the Graphwar II Client

You need your own copy of **Graphwar II v2.0.60** (`Graphwar.pck`, Windows `Graphwar.exe`, or an official `.zip` archive). The build script only reads asset data from the package — it never executes `Graphwar.exe`, loads bundled binaries, or modifies your installation directory.

> **Local Debug Logger Note:** Both the original v2.0.60 binary and this reconstruction listen on TCP port `46868` (`0.0.0.0:46868`, falling back to an OS-assigned port if busy or when `--logger-port 0` is passed) and expose `/log` over HTTP without authentication. Restrict inbound access to the game process on untrusted networks.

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
- `--crash-report-address <ADDR:PORT>` — parsed for CLI compatibility (automatic crash upload is not enabled)

---

## Cleanup & Developer Workflow

- Delete `.gw2-build/` while the game is closed to remove the generated playable client, cached downloads, and portable build tools. Player profiles, campaign saves, and replays remain untouched in Godot's user data directory.
- For development against `client/` directly, extract assets via `bash client/run.sh assets --pck /path/to/Graphwar.pck` and see [`re/README.md`](../re/README.md) and [`re/docs/18-build.md`](../re/docs/18-build.md).
