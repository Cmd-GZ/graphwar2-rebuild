#!/usr/bin/env python3
"""Exercise startup reports using disposable homes and loopback-only TCP."""
import argparse
from pathlib import Path
import re
import socket
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair

PAYLOAD = "  synthetic 错误\t\n".encode()
SCENE = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var path := "user://crash_log.txt"
    var local := ProjectSettings.globalize_path(path)
    if not local.simplify_path().begins_with(OS.get_environment("HOME") + "/") or FileAccess.file_exists(path):
        push_error("Expected an unused private home")
        quit(2)
        return
    print("REPORT_PATH ", local)
    if OS.has_environment("SYNTHETIC_BYTES"):
        var f := FileAccess.open(path, FileAccess.WRITE)
        var data := OS.get_environment("SYNTHETIC_BYTES").hex_decode()
        if not data.is_empty():
            f.store_buffer(data)
        f.close()
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    await create_timer(0.45).timeout
    await finish_audio(scene, active_generators(scene))
''' + AUDIO_CLEANUP


def require(test, reason):
    if not test:
        raise RuntimeError(reason)


def receive(sock):
    sock.setblocking(False)
    chunks = []
    try:
        peer, address = sock.accept()
    except BlockingIOError:
        return None
    with peer:
        peer.settimeout(2)
        while data := peer.recv(4096):
            chunks.append(data)
    try:
        extra, _ = sock.accept()
    except BlockingIOError:
        return b"".join(chunks)
    extra.close()
    raise RuntimeError("unexpected second connection")


def run(program, home, data=PAYLOAD, *, setting="direct", alias=False, refused=False, override="valid"):
    env = isolated_home(home)
    for key in ("GW2_CRASH_REPORTS", "SYNTHETIC_BYTES"):
        env.pop(key, None)
    if data is not None:
        env["SYNTHETIC_BYTES"] = data.hex()
    if setting is not None:
        env["GW2_CRASH_REPORTS"] = setting
    script = home / "report.gd"
    script.write_text(SCENE)
    family = socket.AF_INET6 if alias else socket.AF_INET
    with socket.socket(family) as receiver:
        receiver.bind(("::1" if alias else "127.0.0.1", 0))
        endpoint = ("[::1]" if alias else "127.0.0.1") + f":{receiver.getsockname()[1]}"
        if not refused:
            receiver.listen()
        cli = ["--logger-port=0", "--broker-address=127.0.0.1:9"]
        if override == "valid":
            cli.extend(["--crash_report_address", endpoint] if alias else [f"--crash-report-address={endpoint}"])
        elif override == "invalid":
            cli.append("--crash-report-address=off")
        args = [*program, "--headless", "--script", script, "--max-fps", "60", "--", *cli]
        proc = subprocess.run(args, cwd=home, env=env, capture_output=True, text=True, timeout=42)
        out = proc.stdout
        require(proc.returncode == 0 and "DONE\n" in out and "ERROR:" not in proc.stderr,
                f"{home.name}: {proc.returncode} {out[-600:]} {proc.stderr[-600:]}")
        raw = None if refused else receive(receiver)
    path, = re.findall("^REPORT_PATH (.+)$", out, re.M)
    log = Path(path)
    require(log.resolve().is_relative_to(home.resolve()) and log.name == "crash_log.txt", "path outside test home")
    remaining = log.read_bytes() if log.exists() else None
    messages = re.findall(r"^\[[^\]]+\] src/graphwar_crash_reporter.rs:(\d+) - (.+)$", out, re.M)
    require("src/graphwar_crash_reporter.rs:" not in proc.stderr, "report went to stderr")
    require(("Failed to parse --crash_report_address: off." in out) == (override == "invalid"), out[-480:])
    messages = [(int(n), msg.replace(endpoint, "ENDPOINT")) for n, msg in messages]
    return raw, remaining, messages


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    with pair(args.client, snapshot_client=True) as (stage, original, rebuilt):
        sent = [(62, "Crash report sent to ENDPOINT.")]
        failed = [(68, "Failed to connect to crash report server at ENDPOINT: "
                       'Os { code: 111, kind: ConnectionRefused, message: "Connection refused" }.')]
        delivered = (PAYLOAD, b"", sent)
        whitespace = "\u3000\r \n".encode()
        # Both sides use real FileAccess. The worker's input can differ from disk.
        cases = [
            ("absent", dict(data=None), (None, None, [])),
            ("empty", dict(data=b""), (None, b"", [])),
            ("spaces", dict(data=whitespace), (None, whitespace, [])),
            ("tcp4", {}, delivered),
            ("tcp6", dict(alias=True), delivered),
            ("crlf", dict(data=b"\xef\xbb\xbfA\r\n B\r\n"), (b"A\r\n B\r\n", b"", sent)),
            ("nul", dict(data=b" a\0b\n"), (b" a", b"", sent)),
            ("refused", dict(refused=True), (None, PAYLOAD, failed)),
            ("global_override", dict(setting="global"), delivered),
        ]
        for key, options, expected in cases:
            for label, program in (("original", original), ("rebuilt", rebuilt)):
                result = run(program, stage / f"{key}-{label}", **options)
                require(result == expected, f"{key} {label}: {result!r}")
            print(f"{key} matched", flush=True)

        # Never allow an original process to fall back to a directory lookup.
        retained = None, PAYLOAD, []
        for key, opts in (("default", dict(setting=None)), ("invalid_mode", dict(setting="yes"))):
            require(run(original, stage / f"{key}-original", **opts) == delivered, f"{key} control")
            require(run(rebuilt, stage / f"{key}-rebuilt", **opts) == retained, f"{key} opt-in")
        for key in ("invalid", "missing"):
            require(run(rebuilt, stage / key, override=key) == retained, f"direct mode {key} address")
        print(f"{len(cases)} paired cases and 4 local-only controls passed")


if __name__ == "__main__":
    main()
