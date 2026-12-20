#!/usr/bin/env python3
"""Observe the Linux export and rebuilt client at the same lobby click.

A private HTTP proxy stops directory lookup at CONNECT. It forwards nothing.
Explicit addresses go to a separate, loopback-only broker. No room is joined.
Check the LAN port is free before Battle, busy after it and free on exit.
Use --rebuilt-so in a loopback namespace to stage and verify a player build.
"""
import argparse
import errno
import os
from pathlib import Path
import select
import socket
import subprocess
import tempfile
import time
from unittest.mock import patch

import frame_capture as frames
from broker_scene import check_rooms


def stage_player(work, source):
    import dual_end_pilot as pilot

    pilot.verify_loopback_only_net()
    identity = pilot.verify_player_build_so(source)
    original_sha, pck_sha = pilot.verify_original_assets()
    game_dir = Path(frames.GAME_DIR).resolve()
    if pilot.sha256_file(game_dir / "Graphwar.pck") != pck_sha:
        raise ValueError("original PCK does not match the staged player assets")
    project = pilot.stage_rebuilt(work, source.resolve())
    binding = pilot.verify_client_gdextension_binding(project)
    if binding["identity"]["sha256"] != identity["sha256"]:
        raise ValueError("staged library differs from the requested player build")
    return project, {
        "original": (game_dir / "libgraphwarrust.so", original_sha),
        "ours": (binding["resolved_library"], identity["sha256"]),
    }


def verify_mapped_library(pid, library, digest):
    from dual_end_pilot import sha256_file

    # Compare both name and inode so a staged file replaced after dlopen fails.
    loaded = set()
    for row in Path(f"/proc/{pid}/maps").read_text().splitlines():
        parts = row.split(maxsplit=5)
        if len(parts) != 6 or "x" not in parts[1]:
            continue
        path = Path(parts[5].removesuffix(" (deleted)"))
        if path.name in {"libgraphwarrust.so", "libgw2_rebuild.so"}:
            if parts[5].endswith(" (deleted)"):
                raise ValueError(f"deleted game library in executable mappings: {path}")
            # On subvolumes the device number in maps can differ from st_dev.
            loaded.add((path, int(parts[4])))
    stat = library.stat()
    if loaded != {(library.resolve(), stat.st_ino)} or sha256_file(library) != digest:
        raise ValueError(f"unexpected game library for {pid}: {loaded}, expected {library} ({digest})")


def listener():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(3)
    return sock


def check_help(home):
    exe = Path(frames.GAME_DIR).resolve() / "Graphwar.x86_64"
    env = {**os.environ, "HOME": str(home), "NO_COLOR": "1", "XDG_DATA_HOME": str(home / "data"),
           "XDG_CONFIG_HOME": str(home / "config"), "XDG_CACHE_HOME": str(home / "cache")}
    commands = ([exe], [Path(frames.GODOT).resolve(), "--path", frames.CLIENT])
    for flag in ("--help", "-h", "--version", "-V"):
        outputs = []
        for command in commands:
            result = subprocess.run(command + ["--headless", "--", flag],
                                    cwd=command[0].parent, timeout=15, check=True, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            banner, _, body = result.stdout.partition(b"\n")
            if not banner.startswith(b"Initialize godot-rust ") or result.stderr:
                raise ValueError(f"unexpected startup output for {flag}: {banner!r} {result.stderr!r}")
            outputs.append(body)
        if outputs[0] != outputs[1]:
            raise ValueError(f"output differs for {flag}: {outputs!r}")
        if flag in ("--help", "-h"):
            for fragment in (b"--broker-address <BROKER_ADDRESS>", b"--broadcast-port <BROADCAST_PORT>",
                             b"[default: 42968]", b"[default: 46868]"):
                if fragment not in outputs[0]:
                    raise ValueError(f"help lacks {fragment}")
        elif outputs[0] != b"Graphwar II 0.1.0\n":
            raise ValueError(f"unexpected CLI version: {outputs[0]!r}")
        print(f"{flag}: identical {len(outputs[0])} bytes after godot-rust banner, exit 0", flush=True)


def focus_menu(env, window):
    # Xvfb has no window manager. Without focus a first press may only hover.
    frames.run(["xdotool", "windowfocus", "--sync", window], env, check=True)
    frames.xdo(env, "mousemove", "10", "10")
    end = time.monotonic() + 15
    while time.monotonic() < end:
        # At 1920x1160 this is the left side of the unhovered Battle button.
        rgb = subprocess.check_output(["import", "-window", window, "-crop", "1x1+1005+613",
                                       "-depth", "8", "rgb:-"], env=env, timeout=5)
        if rgb == bytes((26, 59, 45)):
            return
        time.sleep(0.2)
    raise RuntimeError(f"Battle button not ready, last pixel: {tuple(rgb)}")


def observe(broker, proxy):
    ready, _, _ = select.select([broker, proxy], [], [], 8)
    if len(ready) != 1:
        raise RuntimeError(f"expected one connection path, got {len(ready)}")
    peer, _ = ready[0].accept()
    with peer:
        peer.settimeout(5)
        with peer.makefile("rb") as stream:
            if ready[0] is proxy:
                return "proxy", stream.readline(256)
            size = stream.read(2)
            return "broker", size + stream.read(int.from_bytes(size, "big"))


def lan_port(port, occupied=False):
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as udp:
        try:
            udp.bind(("::", port))
        except OSError as error:
            if occupied and error.errno == errno.EADDRINUSE:
                return port
            raise
        if occupied:
            raise RuntimeError(f"LAN UDP port {port} is still free after Battle")
        return udp.getsockname()[1]


DEFAULT_PORT = {"default", "before", "repeated"}
DIRECTORY = DEFAULT_PORT | {"bad_address"}


def probe(side, style, display, home, libraries=None):
    with listener() as broker, listener() as proxy:
        address = "127.0.0.1:%d" % broker.getsockname()[1]
        custom = lan_port(0)
        port = 42968 if style in DEFAULT_PORT else custom
        args = ["--broker-address", address, "--broadcast-port", str(custom)]
        if style == "default":
            args = []
        elif style == "equals":
            args = ["--broker-address=" + address, f"--broadcast-port={custom}"]
        elif style == "aliases":
            args = ["--broker_address=" + address, "--broadcast_port", str(custom)]
        elif style == "repeated":
            args.append(f"--broadcast_port={custom}")
        elif style == "bad_address":
            args[1] = "invalid"
        elif style == "two_addresses":
            # A wrong field would send VersionInfo to the directory proxy.
            args += ["--crash-report-address", "127.0.0.1:%d" % proxy.getsockname()[1]]
        if style not in ("default", "before"):
            args.insert(0, "--")
        proxy_url = "http://127.0.0.1:%d" % proxy.getsockname()[1]
        env = {name: proxy_url for name in (
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")}
        env.update(NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1")
        with patch.dict(os.environ, env):
            for key in ("GW2_BROKER_ADDR", "GW2_BROKER_URL"):
                os.environ.pop(key, None)
            log = home / f"{side}-{style}.log"
            proc, child_env, title, output = frames.start_game(
                side, display, str(home / f"{side}-{style}"), log,
                ["--audio-driver", "Dummy", "--rendering-method", "gl_compatibility"] + args)
        try:
            window = frames.wait_window(display, child_env, title, seconds=15)
            if not window:
                raise RuntimeError(f"{side}: no window\n{log.read_text(errors='replace')[-500:]}")
            focus_menu(child_env, window)
            if libraries is not None:
                verify_mapped_library(proc.pid, *libraries[side])
            if select.select([broker, proxy], [], [], 0)[0]:
                raise RuntimeError(f"{side}: unexpected connection before Battle")
            lan_port(port)
            frames.click(child_env, frames.MENU_PLAY, 0.15)
            try:
                result = observe(broker, proxy)
                if style in DIRECTORY:
                    marker = b'src/graphwar_server_broker_handler.rs:83 - Failed to get global server address.\n'
                    end = time.monotonic() + 5
                    while marker not in log.read_bytes():
                        if proc.poll() is not None or time.monotonic() >= end:
                            raise RuntimeError('missing directory failure after local proxy closed')
                        time.sleep(0.02)
                lan_port(port, occupied=True)
            except (RuntimeError, OSError) as exc:
                raise RuntimeError(f"{side} {style}: {exc}\n{log.read_text(errors='replace')[-800:]}") from exc
            if port != custom:
                lan_port(custom)
        finally:
            frames.kill_proc(proc)
            output.close()
        lan_port(port)
        print(f"{side} {style}: LAN UDP {port} free → bound → released", flush=True)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--display-num", default=169, type=int)
    parser.add_argument("--rebuilt-so", type=Path, help="Verify a staged release player library in a loopback namespace")
    parser.add_argument("--check-rooms", action="store_true", help="Also exercise the room list with loopback fixtures")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        project, libraries = frames.CLIENT, None
        if args.rebuilt_so:
            project, libraries = stage_player(home, args.rebuilt_so)
            print(f"Staged player SHA-256 {libraries['ours'][1]}", flush=True)
        with patch.object(frames, "CLIENT", str(project)):
            run_checks(args.display_num, home, libraries)
            if args.check_rooms:
                check_rooms(Path(project))
                print("Room list, direct handshake and directory failures verified", flush=True)


def run_checks(display_num, home, libraries):
    check_help(home)
    xvfb, display, env, output = frames.start_xvfb(display_num, home / "xvfb.log")
    try:
        if not frames.wait_display(display, env):
            raise RuntimeError("private Xvfb not ready")
        for style in ("default", "separate", "equals", "before", "aliases", "repeated", "bad_address",
                      "two_addresses"):
            orig = probe("original", style, display, home, libraries)
            rebuilt = probe("ours", style, display, home, libraries)
            want = (("proxy", b"CONNECT graphwar.com:443 HTTP/1.1\r\n") if style in DIRECTORY
                    else ("broker", b'\x00\x35{"VersionInfo":{"version":"2.0.60","system":"linux"}}'))
            if not orig == rebuilt == want:
                raise ValueError(f"{style}: original {orig!r} rebuild {rebuilt!r} expected {want!r}")
            print(f"{style}: original = rebuild = {orig!r}", flush=True)
    finally:
        frames.kill_proc(xvfb)
        output.close()


if __name__ == "__main__":
    main()
