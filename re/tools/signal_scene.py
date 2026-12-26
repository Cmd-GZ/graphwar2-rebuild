#!/usr/bin/env python3
"""Compare SIGUSR output and delivery order in two disposable Linux Godot children."""
import argparse
import os
from pathlib import Path
import re
import signal
import subprocess
import time

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair

ORDER = [signal.SIGUSR2, signal.SIGUSR1, signal.SIGUSR1]
SCENE = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    for i in 6:
        await process_frame
    for i in 3:
        print("PARK ", i)
        OS.delay_msec(850)
        print("WAKE ", i)
        for frame in 8:
            await process_frame
        print("DRAINED ", i)
    await finish_audio(scene, active_generators(scene))
''' + AUDIO_CLEANUP


def require(condition, msg):
    if not condition:
        raise RuntimeError(msg)


def check_output(text, err, original):
    require("ERROR:" not in err and "Signal " not in err and "Backtrace: " not in err, err[-360:])
    require(re.findall(r"^Signal (-?\d+)$", text, re.M) == [str(int(s)) for s in ORDER], "signal order")
    require(text.count("Backtrace: ") == len(ORDER), "backtrace count")
    spans = []
    for n, sig in enumerate(ORDER):
        segment = text.split(f"PARK {n}\n", 1)[1].split(f"DRAINED {n}\n", 1)
        require(len(segment) == 2, f"missing frame boundary {n}")
        part = segment[0]
        require(part.count(f"WAKE {n}\n") == 1, f"sleep {n}")
        before, after = part.split(f"WAKE {n}\n")
        active, silent = (before, after) if original else (after, before)
        require(not silent.strip(), f"unexpected output during idle phase: {silent[:130]}")
        require(re.match(rf"^Signal {int(sig)}\nBacktrace: +0: ", active) and active.endswith("\n\n"),
                f"unexpected capture {n}: {active[:150]!r} ... {active[-85:]!r}")
        spans.append(len(re.findall(r"^\s*\d+: ", active, re.M)) + 1)
    return spans


def run(home, program, original):
    env = dict(isolated_home(home), RUST_BACKTRACE="0", RUST_LIB_BACKTRACE="0")
    script = home / "signals.gd"
    script.write_text(SCENE)
    args = [*program, "--headless", "--disable-crash-handler", "--script", script, "--max-fps", "60",
            "--", "--logger-port=0", "--broker-address=127.0.0.1:9", "--crash-report-address=127.0.0.1:9"]
    out, err = home / "stdout", home / "stderr"
    with out.open("wb") as dst, err.open("wb") as errors:
        proc = subprocess.Popen(args, env=env, cwd=home, stdout=dst, stderr=errors)
        try:
            # Never accept an existing PID. Use the pidfd of this test's own child.
            handle = os.pidfd_open(proc.pid)
            try:
                for n, sig in enumerate(ORDER):
                    until = time.monotonic() + 22
                    while f"PARK {n}\n".encode() not in out.read_bytes():
                        require(proc.poll() is None and time.monotonic() < until,
                                f"child stalled before {n}: {err.read_bytes()[-250:]!r}")
                        time.sleep(0.01)
                    time.sleep(0.07)
                    caught = Path(f"/proc/{proc.pid}/status").read_text().split("SigCgt:")[1].split()[0]
                    require(all(int(caught, 16) & (1 << (s-1)) for s in set(ORDER)), "handler missing")
                    require(f"WAKE {n}\n".encode() not in out.read_bytes(), "missed the parked interval")
                    signal.pidfd_send_signal(handle, sig)
            finally:
                os.close(handle)
            require(proc.wait(20) == 0, f"child exit {proc.returncode}: {err.read_bytes()[-220:]!r}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    counts = check_output(out.read_text(), err.read_text(), original)
    print(home.name, "before wake" if original else "after wake", "frames", counts, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        run(work / "original", original, True)
        run(work / "rebuilt", rebuilt, False)


if __name__ == "__main__":
    main()
