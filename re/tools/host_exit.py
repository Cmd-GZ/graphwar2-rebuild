#!/usr/bin/env python3
"""Compare normal host exit with and without GDB in a private Linux loopback namespace."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile

from host_exit_watch import ABSENT, EVENTS, HOST, LIB, PRESENT, require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PINS = {
    HOST: "3154bb4465f616e24b811dd576e9230022872cd80f8d5ab854efed2716b926d4",
    LIB: "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
    "Graphwar.pck": "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a",
}


def verify(folder):
    for name, pin in PINS.items():
        path = folder / name
        require(path.is_file() and sha256(path.read_bytes()).hexdigest() == pin, name)


def command(exe, debug, room=False):
    gui = [
        "--windowed",
        "--resolution",
        "1920x1160",
        "--position",
        "0,0",
        "--display-driver",
        "x11",
        "--audio-driver",
        "Dummy",
        "--rendering-driver",
        "opengl3",
        "--rendering-method",
        "gl_compatibility",
    ]
    args = [
        str(exe),
        *(gui if room else ["--headless", "--quit-after", "120"]),
        "--max-fps",
        "60",
        "--",
        "--broker-address=127.0.0.1:9",
        "--logger-port=0",
        "--crash-report-address=127.0.0.1:9",
    ]
    if not debug:
        return args
    watch = str(HERE / "host_exit_watch.py")
    cmd = [
        "/usr/bin/gdb",
        "-nx",
        "-q",
        "--batch",
        "--return-child-result",
        "-iex",
        "set auto-load off",
        "-iex",
        "set debuginfod enabled off",
    ]
    for step in (
        "set confirm off",
        "set pagination off",
        "set startup-with-shell off",
        "set disable-randomization off",
        "set non-stop off",
        "set print thread-events off",
        "set follow-fork-mode parent",
        "set detach-on-fork on",
        "catch load libgraphwarrust[.]so$",
        "run",
        f"python exec(open({watch!r}, encoding='utf-8').read()); observe({room!r})",
    ):
        cmd += ["-ex", step]
    return [*cmd, "--args", *args]


def validate(log, rc, debug, room=False):
    require(rc == 0, f"command exit {rc}")
    require(log.count("Godot Engine v4.7.stable.official") == 1, "engine banner")
    require(
        not re.search(
            r"ERROR:|panicked at|received signal|terminated with signal|Python Exception|"
            r"^Traceback|^Fatal |^FATAL:|^ERROR ",
            log,
            re.M,
        ),
        "inspect failed run",
    )
    reports = re.findall(r"^HOST_EXIT (.*)$", log, re.M)
    marks = re.findall(r"^HOST_MARK (.*)$", log, re.M)
    if room:
        require(
            log.count("Game server thread stopping normally (self.running set to false).") == 1,
            "room shutdown missing",
        )
    worker = ["search", "returned", "exited", "task-gone"] if room and debug else []
    ordered = re.findall(r"^HOST_(?:WORKER|MARK) (.*)$", log, re.M)
    require(ordered == worker + (EVENTS if debug else []), "missing or out-of-order evidence")
    if not debug:
        require(not (reports or marks), "unexpected monitor output")
        return {"exit": rc}
    require(len(reports) == 1 and marks == EVENTS, "incomplete or duplicate trace")
    trace = json.loads(reports[0])
    require(
        trace["events"] == EVENTS
        and trace["before"] == PRESENT
        and trace["after"] in (PRESENT, ABSENT)
        and type(trace["result"]) is int
        and type(trace["exit"]) is int
        and trace["exit"] == trace["result"] == 0,
        "incomplete or unsuccessful close",
    )
    if room:
        trace["worker"] = worker
    return trace


def run(work, logs, debug, room):
    name = "observed" if debug else "plain"
    home = work / name
    home.mkdir(mode=0o700)
    env = dict(
        PATH="/usr/bin",
        HOME=str(home),
        TMPDIR=str(home),
        LANG="C.UTF-8",
        DEBUGINFOD_URLS="",
        GODOT_SILENCE_ROOT_WARNING="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    for category in ("DATA_HOME", "CONFIG_HOME", "CACHE_HOME", "STATE_HOME", "RUNTIME_DIR"):
        path = home / category
        path.mkdir(mode=0o700)
        env[f"XDG_{category}"] = str(path)
    verify(work)
    output = logs / f"{name}.log"
    cmd = command(work / HOST, debug, room)
    if room:
        from host_exit_room import play

        rc = play(cmd, work, env, output, debug)
    else:
        with output.open("xb") as stream:
            rc = subprocess.run(
                ["/usr/bin/timeout", "-k", "5", "90", *cmd],
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                check=False,
            ).returncode
    (logs / f"{name}.exit").write_text(str(rc) + "\n")
    summary = validate(output.read_text(errors="replace"), rc, debug, room)
    print(name, json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--pins-only", action="store_true")
    action.add_argument("--live", action="store_true")
    action.add_argument(
        "--room", action="store_true", help="drive an offline local room on a private Xvfb display"
    )
    args = parser.parse_args()
    original = ROOT / ".reference/game"
    verify(original)
    if args.pins_only:
        print("Three file hashes matched. No process started.")
        return
    require(
        {name for _, name in socket.if_nameindex()} == {"lo"},
        "loopback-only environment required",
    )
    staging = ROOT / ".agent-work"
    staging.mkdir(exist_ok=True)
    logs = Path(tempfile.mkdtemp(prefix="host-exit-", dir=staging))
    print("Local logs:", logs, flush=True)
    with tempfile.TemporaryDirectory(dir=logs) as tmp:
        work = Path(tmp)
        for name in PINS:
            shutil.copyfile(original / name, work / name)
            (work / name).chmod(0o500 if name == HOST else 0o400)
        for debug in (False, True):
            run(work, logs, debug, args.room)
            verify(work)


if __name__ == "__main__":
    main()
