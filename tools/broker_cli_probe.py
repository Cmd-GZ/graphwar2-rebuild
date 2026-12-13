#!/usr/bin/env python3
"""Observe the Linux export and rebuilt client at the same lobby click.

A private HTTP proxy stops directory lookup at CONNECT. It forwards nothing.
Explicit addresses go to a separate, loopback-only broker. No room is joined.
"""
import argparse
import os
from pathlib import Path
import select
import socket
import subprocess
import tempfile
import time
from unittest.mock import patch

import frame_capture as frames


def listener():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(3)
    return sock


def check_help(home):
    exe = Path(frames.GAME_DIR).resolve() / "Graphwar.x86_64"
    result = subprocess.run(
        [exe, "--headless", "--", "--help"], cwd=exe.parent, timeout=15, check=True,
        env={**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / "data"),
             "XDG_CONFIG_HOME": str(home / "config"), "XDG_CACHE_HOME": str(home / "cache")},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    for expected in ("--broker-address <BROKER_ADDRESS>", "[default: 42968]", "[default: 46868]"):
        if expected not in result.stdout:
            raise ValueError(f"original help lacks {expected}")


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


def probe(side, style, display, home):
    with listener() as broker, listener() as proxy:
        address = "127.0.0.1:%d" % broker.getsockname()[1]
        args = ["--broker-address", address]
        if style == "equals":
            args = ["--broker-address=" + address]
        if style != "before":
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
            if not frames.wait_window(display, child_env, title, seconds=15):
                raise RuntimeError(f"{side}: no window\n{log.read_text(errors='replace')[-500:]}")
            time.sleep(1.7)
            if select.select([broker, proxy], [], [], 0)[0]:
                raise RuntimeError(f"{side}: unexpected connection before Battle")
            frames.click(child_env, frames.MENU_PLAY, 0.15)
            return observe(broker, proxy)
        finally:
            frames.kill_proc(proc)
            output.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--display-num", default=169, type=int)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        check_help(home)
        xvfb, display, env, output = frames.start_xvfb(args.display_num, home / "xvfb.log")
        try:
            if not frames.wait_display(display, env):
                raise RuntimeError("private Xvfb not ready")
            for style in ("separate", "equals", "before"):
                orig = probe("original", style, display, home)
                rebuilt = probe("ours", style, display, home)
                want = (("proxy", b"CONNECT graphwar.com:443 HTTP/1.1\r\n") if style == "before"
                        else ("broker", b'\x00\x35{"VersionInfo":{"version":"2.0.60","system":"linux"}}'))
                if not orig == rebuilt == want:
                    raise ValueError(f"{style}: original {orig!r} rebuild {rebuilt!r} expected {want!r}")
                print(f"{style}: original = rebuild = {orig!r}", flush=True)
        finally:
            frames.kill_proc(xvfb)
            output.close()


if __name__ == "__main__":
    main()
