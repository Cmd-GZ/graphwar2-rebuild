#!/usr/bin/env python3
"""Shared loopback-only staging and verification harness for R01, SG-03, and SG-04.

Strictly offline and loopback-only:
  - Enforces `{name for _, name in socket.if_nameindex()} == {'lo'}` before running
    any process or binding any local loopback socket (`127.0.0.1` / `::1`).
  - Uses fresh per-run disposable `HOME` and XDG directories inside caller-owned
    temporary directories. Never reads or writes a user profile.
  - Zero bare `assert` statements (`python -O`-safe).
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile

TOOLS_DIR = Path(__file__).resolve().parent
RE_DIR = TOOLS_DIR.parent
REPO_ROOT = RE_DIR.parent
BUILD_SUPPORT = REPO_ROOT / "build_support"
if str(BUILD_SUPPORT) not in sys.path:
    sys.path.insert(0, str(BUILD_SUPPORT))

PIN_LINUX_SO = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
PIN_PCK = "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a"
PIN_WIN_DLL = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"

# Clean audio teardown before SceneTree.quit() so Godot exits cleanly.
AUDIO_CLEANUP_GD = r'''
func active_generators(container):
    var ids := []
    for player in container.find_children("*", "AudioStreamPlayer", true, false):
        if player.playing and player.stream is AudioStreamGenerator:
            ids.append(player.get_stream_playback().get_instance_id())
    return ids

func finish_audio(container, playing):
    var sounds: Array[String] = []
    for path in ["res://sounds/", "res://assets/sounds/"]:
        for name in ["pop", "unpop", "squash", "spark", "explosion"]:
            var file_name = path + name + ".mp3"
            if ResourceLoader.has_cached(file_name):
                sounds.append(file_name)
    if sounds.size() != 5:
        push_error("Expected five in-game effect streams, got " + str(sounds))
        quit(4)
        return
    container.queue_free()
    var deadline := Time.get_ticks_msec() + 1500
    while not sounds.is_empty() or not playing.is_empty():
        await process_frame
        for i in range(sounds.size() - 1, -1, -1):
            if not ResourceLoader.has_cached(sounds[i]):
                sounds.remove_at(i)
        for i in range(playing.size() - 1, -1, -1):
            if not is_instance_id_valid(playing[i]):
                playing.remove_at(i)
        if (not sounds.is_empty() or not playing.is_empty()) and Time.get_ticks_msec() >= deadline:
            push_error("Live audio after teardown: " + str([sounds, playing.size()]))
            quit(5)
            return
    print("DONE")
    quit()
'''


class VerifyError(RuntimeError):
    """Explicit verification failure (never stripped by `python -O`)."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def check_loopback_interfaces(ifaces: list[tuple[int, str]] | set[str]) -> None:
    names = {item[1] if isinstance(item, tuple) else item for item in ifaces}
    require(
        names == {"lo"},
        f"refusing to run outside a loopback-only network namespace (interfaces={sorted(names)})",
    )


def require_loopback_only() -> None:
    check_loopback_interfaces(socket.if_nameindex())


def find_reference_dir(explicit: Path | None = None) -> Path:
    if explicit is not None:
        resolved = explicit.resolve()
        require(resolved.is_dir(), f"reference directory not found: {resolved}")
        return resolved
    for key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        val = os.environ.get(key)
        if val:
            cand = Path(val).resolve()
            if cand.is_dir():
                return cand
    local = REPO_ROOT / ".reference"
    if local.is_dir():
        return local.resolve()
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand.resolve()
    except (OSError, subprocess.CalledProcessError):
        pass
    raise VerifyError(f"cannot locate read-only .reference directory from {REPO_ROOT}")


def verify_reference_pins(ref: Path) -> dict[str, Path]:
    paths = {
        "linux_so": ref / "game" / "libgraphwarrust.so",
        "pck": ref / "game" / "Graphwar.pck",
        "godot": ref / "godot" / "Godot_v4.7.2-stable_linux.x86_64",
        "win_dll": ref / "windows" / "graphwarrust-2.0.60.dll",
    }
    for key, p in paths.items():
        require(p.is_file(), f"missing reference file {key}: {p}")
    require(sha256_file(paths["linux_so"]) == PIN_LINUX_SO, "original Linux libgraphwarrust.so SHA-256 mismatch")
    require(sha256_file(paths["pck"]) == PIN_PCK, "original Graphwar.pck SHA-256 mismatch")
    require(sha256_file(paths["win_dll"]) == PIN_WIN_DLL, "original Windows graphwarrust-2.0.60.dll SHA-256 mismatch")
    return paths


def inspect_rebuilt_so(so_path: Path) -> dict[str, object]:
    """Validate an ELF64 x86-64 rebuilt GDExtension shared object and classify player vs dev."""
    require(so_path.is_file(), f"rebuilt shared library missing: {so_path}")
    head = so_path.read_bytes()[:64]
    require(len(head) >= 24 and head[:4] == b"\x7fELF", f"not an ELF binary: {so_path}")
    ei_class, ei_data = head[4], head[5]
    e_type, e_machine = struct.unpack_from("<HH", head, 16)
    require(ei_class == 2 and ei_data == 1, f"expected ELF64 LE: {so_path}")
    require(e_type == 3 and e_machine == 62, f"expected x86-64 ET_DYN: {so_path}")

    dyns = subprocess.check_output(
        ["nm", "-D", "--defined-only", str(so_path)],
        text=True,
        stderr=subprocess.DEVNULL,
    )
    dyn_names = {line.split()[-1] for line in dyns.splitlines() if len(line.split()) >= 3}
    require("gdext_rust_init" in dyn_names, f"missing gdext_rust_init export in {so_path}")

    # Check if research scaffold (`_scaffold`) symbols or diag exports are present.
    has_scaffold = any(n.startswith("gw2_diag_") or "_scaffold" in n for n in dyn_names)
    if not has_scaffold:
        raw = so_path.read_bytes()
        has_scaffold = b"gw2_rebuild::_scaffold" in raw or b"BrokerTickSummary" in raw
    return {
        "path": str(so_path.resolve()),
        "sha256": sha256_file(so_path),
        "size": so_path.stat().st_size,
        "has_scaffold": has_scaffold,
        "flavor": "dev" if has_scaffold else "player",
    }


def isolated_env(home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Create a clean, isolated environment pointing strictly at `home`."""
    home.mkdir(parents=True, exist_ok=True)
    for sub in ("DATA", "CONFIG", "CACHE"):
        (home / sub).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    for key in (
        "WAYLAND_DISPLAY",
        "GW2_BROKER_ADDR",
        "GW2_BROKER_URL",
        "GW2_CRASH_REPORTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        env.pop(key, None)
    env.update(
        {
            "HOME": str(home),
            "XDG_DATA_HOME": str(home / "DATA"),
            "XDG_CONFIG_HOME": str(home / "CONFIG"),
            "XDG_CACHE_HOME": str(home / "CACHE"),
            "GODOT_SILENCE_ROOT_WARNING": "1",
            "GW2_BROKER_ADDR": "off",
        }
    )
    if extra:
        env.update(extra)
    return env


def stage_original_dir(work: Path, refs: dict[str, Path]) -> list[str]:
    orig_dir = work / "original"
    orig_dir.mkdir(parents=True, exist_ok=True)
    engine = orig_dir / "Graphwar.x86_64"
    shutil.copy2(refs["godot"], engine)
    shutil.copy2(refs["pck"], orig_dir / "Graphwar.pck")
    shutil.copy2(refs["linux_so"], orig_dir / "libgraphwarrust.so")
    return [str(engine), "--main-pack", str(orig_dir / "Graphwar.pck")]


def stage_rebuilt_client(work: Path, name: str, refs: dict[str, Path], so_path: Path) -> Path:
    """Stage a fresh Godot client project with pinned PCK assets and `so_path`, then run --import."""
    from build_client import stage_views
    from client_assets import stage_sounds, verify_sounds
    from extract_assets import prepare_assets

    stage = (work / name).resolve()
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)
    stage_views(REPO_ROOT / "client", stage)
    prepare_assets(refs["pck"], stage / "assets")
    stage_sounds(stage)
    shutil.copyfile(so_path, stage / "libgw2_rebuild.so")
    import_home = (work / f"import_{name}").resolve()
    env = isolated_env(import_home)
    proc = subprocess.run(
        [str(refs["godot"]), "--headless", "--path", str(stage), "--import"],
        cwd=stage,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
    )
    require(
        proc.returncode == 0,
        f"Godot --import failed for {name} (rc={proc.returncode}):\n{proc.stdout[-2000:]}",
    )
    verify_sounds(stage)
    return stage


def verify_staged_client(client_dir: Path, expected_flavor: str | None = None) -> dict[str, object]:
    require((client_dir / "project.godot").is_file(), f"missing project.godot in {client_dir}")
    require((client_dir / ".godot").is_dir(), f"missing imported .godot/ in {client_dir}")
    info = inspect_rebuilt_so(client_dir / "libgw2_rebuild.so")
    if expected_flavor is not None:
        require(
            info["flavor"] == expected_flavor,
            f"client {client_dir} has flavor={info['flavor']}, expected {expected_flavor}",
        )
    return info


@contextmanager
def staged_suite(
    *,
    reference: Path | None = None,
    player_client: Path | None = None,
    player_so: Path | None = None,
    dev_client: Path | None = None,
    dev_so: Path | None = None,
    require_dev: bool = False,
):
    """Yield (work_dir, refs, cmds, meta) inside a fresh temporary directory."""
    require_loopback_only()
    ref = find_reference_dir(reference)
    refs = verify_reference_pins(ref)

    with tempfile.TemporaryDirectory(prefix="gw2-r01-sg0304-") as tmp:
        work = Path(tmp)
        cmds: dict[str, list[str]] = {
            "original": stage_original_dir(work, refs),
        }
        meta: dict[str, object] = {
            "reference": str(ref),
            "original_so_sha256": PIN_LINUX_SO,
            "original_pck_sha256": PIN_PCK,
            "original_win_dll_sha256": PIN_WIN_DLL,
        }

        if player_client is not None:
            p_dir = player_client.resolve()
            meta["player"] = verify_staged_client(p_dir, expected_flavor="player")
            cmds["player"] = [str(refs["godot"]), "--path", str(p_dir)]
        elif player_so is not None:
            info = inspect_rebuilt_so(player_so)
            require(info["flavor"] == "player", f"--player-so must be a player-build library, got {info['flavor']}")
            p_dir = stage_rebuilt_client(work, "player_client", refs, player_so)
            meta["player"] = info
            cmds["player"] = [str(refs["godot"]), "--path", str(p_dir)]
        else:
            raise VerifyError("must supply either --player-client or --player-so")

        if dev_client is not None:
            d_dir = dev_client.resolve()
            meta["dev"] = verify_staged_client(d_dir, expected_flavor="dev")
            cmds["dev"] = [str(refs["godot"]), "--path", str(d_dir)]
        elif dev_so is not None:
            info = inspect_rebuilt_so(dev_so)
            require(info["flavor"] == "dev", f"--dev-so must be a dev/gdext-bindings library, got {info['flavor']}")
            d_dir = stage_rebuilt_client(work, "dev_client", refs, dev_so)
            meta["dev"] = info
            cmds["dev"] = [str(refs["godot"]), "--path", str(d_dir)]
        elif require_dev:
            raise VerifyError("must supply either --dev-client or --dev-so")

        yield work, refs, cmds, meta


def verify_proc_maps_so(pid: int, expected_name: str) -> str:
    """Confirm the running child process mapped the expected native game library."""
    maps = Path(f"/proc/{pid}/maps").read_text(encoding="utf-8", errors="replace")
    found = set()
    for line in maps.splitlines():
        parts = line.split(maxsplit=5)
        if len(parts) == 6 and "x" in parts[1]:
            p = Path(parts[5].removesuffix(" (deleted)"))
            if p.name in {"libgraphwarrust.so", "libgw2_rebuild.so"}:
                require(not parts[5].endswith(" (deleted)"), f"deleted library mapped: {p}")
                found.add(p.name)
    require(found == {expected_name}, f"PID {pid} mapped libraries {sorted(found)}, expected [{expected_name}]")
    return expected_name


def pick_loopback_port(family: int = socket.AF_INET) -> int:
    host = "::1" if family == socket.AF_INET6 else "127.0.0.1"
    with socket.socket(family, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])
