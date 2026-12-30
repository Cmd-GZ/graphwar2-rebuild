#!/usr/bin/env python3
"""Compare long UTF-8 edits, requests and history in fixed and hosted Linux rooms.

Run with --check in a private loopback-only namespace. The fixed room never
calculates a shot. The host submits only the shorter final pair of expressions.
"""

import argparse
import json
from pathlib import Path
import socket
import subprocess

from godot_pair import REPO_ROOT, isolated_home, pair

FIXED = Path(__file__).with_name("input_room_live.gd").resolve()
HOST = Path(__file__).with_suffix(".gd").resolve()
READY = "x" + "中" * 630 + "+4"
UPDATED = "x+" + "中" * 668 + "7"


def examples():
    for n in (127, 128, 129, 255, 256, 257, 511, 512, 513, 999, 1000, 1001, 1023, 1024, 1025, 1900):
        m, r = divmod(n - 3, 3)
        yield f"cn{n}", "x" + "中" * m + " " * r + "+2"
    for n in (127, 128, 129, 256, 512, 1024, 1900):
        yield f"ascii{n}", "x" + " " * (n - 3) + "+2"
    yield "astral", "x" + "😀" * 216 + "+2"
    yield "combining", "x" + "漢\u0301" * 220 + "+2"
    yield "term", "π" + "\u3000" * 420 + "+2"
    yield "math", "+".join(["sin(π)+cos(π)"] * 15)
    yield "short", "x+2"


COMMON = list(examples())
FULL = [("full_cn", "x" + "中" * 1340 + "+2"), ("full_term", "π" + "\u3000" * 1339 + "  +2")]
FIXED_CASES = COMMON + FULL + [("full_tail", "x" + "中" * 1340 + " +2"), ("final_short", "x+2")]
HOST_CASES = (
    COMMON
    + [("verylong", "x" + "中" * 1312 + "+2")]
    + FULL
    + [
        ("reset", "x+3"),
        ("ready_now", READY),
        ("submitted", READY),
        ("updated_after_ready", UPDATED),
    ]
)


def frame(kind, **fields):
    raw = json.dumps({kind: fields}, separators=(",", ":"), ensure_ascii=False)
    if len(raw.encode()) > 4096:
        raise ValueError(f"Unexpected {kind} fixture size")
    return raw


def info(owner, text, corrected=None):
    return frame("FunctionInfo", owner_id=owner, function=text, corrected_function=corrected)


def check_history(view, text, label):
    formatted = "".join(f"\u200b{c}\u200b" if c in "+-*/^()" else c for c in text)
    assert any(line.endswith(": f(x) = " + formatted) for line in view.splitlines()), label


def check_editor(row, label, text):
    assert row[:4] == [label, 0, text, len(text)], f"{label}: editor or scalar column"


def check_fixed(rows):
    for (label, text), row in zip(FIXED_CASES, rows, strict=True):
        check_editor(row, label, text)
        edits, submitted, view = row[6:]
        update = frame("FunctionUpdateRequest", player_id=70, function=text)
        fire = frame("FunctionFireRequest", player_id=70)
        assert edits == [update] and submitted == [update, fire], f"{label}: request bytes"
        check_history(view, text, label)
    return rows


def check_host(rows, ids, side):
    local, remote = ids
    assert local != remote and len(str(local)) == 3, (
        "expected separate soldiers and a three-digit owner"
    )
    check_editor(rows[0], "initial", "")
    assert rows[0][7] == "WaitingForFunctions" and info(local, "") in rows[0][6], (
        "initial host state"
    )
    stable = []
    for (label, text), row in zip(HOST_CASES, rows[1:-1], strict=True):
        check_editor(row, label, text)
        packets, state, view = row[6:]
        expected = [info(local, text)]
        if label == "submitted":
            expected.append(frame("FunctionFire", soldier_id=local))
        assert state == "WaitingForFunctions" and packets == expected, f"{label}: host broadcasts"
        if label.startswith("full_"):
            assert len(packets[0].encode()) == 4096, label
        check_history(view, text, label)
        # IDs, offsets and the display order of the two players vary by game.
        stable.append(row[:5])

    check_editor(rows[-1], "calculated", UPDATED)
    offset, packets, state, view = rows[-1][5:]
    assert state == "SynchronizingResults" and offset == rows[-2][5], "calculation state or offset"
    assert packets[:2] == [info(remote, "x-x"), frame("FunctionFire", soldier_id=remote)], (
        "second fire"
    )
    corrected = UPDATED + offset.removesuffix(" ")
    local_info = info(local, UPDATED, corrected)
    assert len(packets) == 4 and local_info in packets[2:], "post-submit edit or correction"
    check_history(view, corrected, "calculated")
    (other,) = [packet for packet in packets[2:] if packet != local_info]
    remote_text = json.loads(other)["FunctionInfo"]["corrected_function"]
    assert remote_text.startswith("x-x") and other == info(remote, "x-x", remote_text), (
        "second correction"
    )
    check_history(view, remote_text, "second correction")
    print(
        f"{side}: {len(stable)} waiting edits, two 4096-byte broadcasts, "
        f"{len(local_info.encode())}-byte corrected broadcast"
    )
    return stable


def read_trace(log, hosted):
    if any(token in log for token in ("ERROR:", "FAIL ", "panicked at")):
        raise ValueError("Godot probe failed")
    lines = log.splitlines()
    (done,) = [line[5:] for line in lines if line.startswith("DONE ")]
    rows = [json.loads(line[4:]) for line in lines if line.startswith("OBS ")]
    if hosted:
        return rows, json.loads(done)
    (hello,) = [json.loads(line[6:]) for line in lines if line.startswith("HELLO ")]
    assert done == "long" and {"NewConnectionRequest", "NewPlayerRequest", "TickRequest"} <= set(
        hello
    )
    return rows, None


def launch(work, program, side, hosted, probe="long"):
    mode = "host" if hosted else "fixed"
    env = dict(
        isolated_home(work / f"{side}-{mode}"),
        USERNAME="Alpha",
        USER="Alpha",
        LOGNAME="Alpha",
        TMPDIR=str(work),
        GW2_INPUT_PROBE=probe,
    )
    if probe == "long":
        env["GW2_LONG_CASES"] = json.dumps(HOST_CASES if hosted else FIXED_CASES, ensure_ascii=False)
    cmd = [
        *program,
        "--headless",
        "--max-fps",
        "100",
        "--quit-after",
        "2800",
        "--script",
        HOST if hosted else FIXED,
        "--",
        "--broker-address=127.0.0.1:9",
        "--crash-report-address=127.0.0.1:9",
        "--broadcast-port=0",
    ]
    if hosted:
        with socket.socket(socket.AF_INET6) as sock:
            sock.bind(("::1", 0))
            port = str(sock.getsockname()[1])
        env["GW2_LONG_PORT"] = port
        cmd.append("--server-port=" + port)
    return subprocess.run(
        cmd,
        cwd=work,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        timeout=35,
    )


def run(work, program, side, hosted):
    mode = "host" if hosted else "fixed"
    proc = launch(work, program, side, hosted)
    try:
        if proc.returncode:
            raise ValueError(f"Godot exit status {proc.returncode}")
        rows, ids = read_trace(proc.stdout, hosted)
        return check_host(rows, ids, side) if hosted else check_fixed(rows)
    except (AssertionError, ValueError) as error:
        tail = "\n".join(s[:200] for s in proc.stdout.splitlines() if not s.startswith("OBS "))
        raise ValueError(f"{side} {mode}: {error}\n{tail[-1200:]}") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    with pair(args.client, snapshot_client=True) as (work, original, client):
        for hosted in (False, True):
            expected = run(work, original, "reference", hosted)
            actual = run(work, client, "rebuild", hosted)
            for left, right in zip(expected, actual, strict=True):
                assert left == right, f"{left[0]} differs between Linux builds"
            if not hosted:
                print(
                    f"{len(expected)} identical fixed-room observations, "
                    f"{sum(len(r[6]) + len(r[7]) for r in expected)} byte-identical requests"
                )
    print("Long input checks passed")


if __name__ == "__main__":
    main()
