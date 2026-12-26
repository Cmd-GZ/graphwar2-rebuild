#!/usr/bin/env python3
"""Read-only Linux 2.0.60 hardware breakpoints in newly launched local rooms.

Use a private loopback-only namespace. The original bot also tests candidate
curves at these instructions. Keep the room thread and candidate counts apart.
"""

import argparse
import gzip
import hashlib
import inspect
import json
import math
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile

from godot_pair import FILES, GAME, GODOT, REPO_ROOT as ROOT
from id_lifetime_templates import DRIVER_GDSCRIPT

ENGINE_SHA = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
SINE = "sin(17*x)"


def monitor():
    import gdb
    import json
    import math
    import struct

    def require(value, info):
        if not value:
            raise ValueError(info)

    def reg(name):
        return int(gdb.parse_and_eval("$" + name))

    def read(p, n):
        return bytes(inferior.read_memory(p, n))

    def num(p, n=8):
        return int.from_bytes(read(p, n), "little")

    inferior = gdb.selected_inferior()
    with open(f"/proc/{inferior.pid}/maps") as maps:
        [base] = [
            int(line.split("-")[0], 16)
            for line in maps
            if line.split()[-1].endswith("/libgraphwarrust.so") and not int(line.split()[2], 16)
        ]
    sites = {
        0x3C4452: ("ecx", "r12", 0x3C4456, 0x3C4640, 0x3C445C, "3b4c24400f84e4010000"),
        0x3C3E81: ("r12d", "rcx", 0x3C3E86, 0x3C3E30, 0x3C3E88, "443b64244074a8"),
    }
    for offset, (*_, code) in sites.items():
        require(read(base + offset, len(code) // 2).hex() == code, offset)
    for offset in [0x4500C0, 0x3C3DCE, *sites]:
        gdb.Breakpoint(f"*{base + offset}", type=gdb.BP_HARDWARE_BREAKPOINT, internal=True)
    server = None
    paths = []
    side = [0, 0, 0]
    while True:
        gdb.execute("continue", to_string=True)
        if not inferior.pid:
            break
        pc = reg("rip") - base
        thread = gdb.selected_thread().global_num
        if pc == 0x4500C0:
            require(server is None, "unexpected second server")
            server = thread
            continue
        require(server is not None and (pc == 0x3C3DCE or pc in sites), (server, pc))
        sp = reg("rsp")
        owner = num(sp + 0x40, 4)
        if pc == 0x3C3DCE:
            vec = num(sp + 0x198)
            n = num(vec + 16)
            require(owner == num(vec + 24, 4) and n == num(sp + 8) < 100000, (owner, n))
            if thread != server:
                side[0] += 1
                continue
            pts = list(struct.iter_unpack("<dd", read(num(vec + 8), 16 * n))) if n else []
            spans = []
            for j, (x, y) in enumerate(pts):
                if math.hypot(x - pts[0][0], y - pts[0][1]) < 0.5:
                    if spans and j - 1 == spans[-1][1]:
                        spans[-1][1] = j
                    else:
                        spans.append([j, j])
            paths.append(
                dict(
                    owner=owner,
                    length=n,
                    start=pts[0] if n else None,
                    end_x=pts[-1][0] if n else None,
                    inside=spans,
                    comparisons=[],
                )
            )
            continue
        target, bucket, jump, skip, other, _ = sites[pc]
        entity = reg(target) & 0xFFFFFFFF
        slot = reg(bucket) - 32
        require(num(slot, 4) == entity, entity)
        pos = struct.unpack("<ddd", read(slot + 8, 24))
        gdb.execute("set scheduler-locking step")
        gdb.execute("stepi", to_string=True)
        zf = bool(reg("eflags") & 64)
        require(reg("rip") == base + jump and zf == (owner == entity), (pc, owner, entity, zf))
        gdb.execute("stepi", to_string=True)
        dest = reg("rip") - base
        require(dest == (skip if zf else other) and gdb.selected_thread().global_num == thread, dest)
        if thread != server:
            side[1] += 1
            side[2] += zf
            continue
        path = paths[-1]
        require(path["owner"] == owner and bool(path["length"]) == (pc == 0x3C4452), path)
        if zf and path["length"]:
            require((*path["start"], 0.5) == pos, pos)
        path["comparisons"].append([hex(pc), entity, hex(dest)])
    require(int(gdb.parse_and_eval("$_exitcode")) == 0, "abnormal exit")
    with open("branch.json", "w") as f:
        json.dump(dict(server_paths=paths, other_threads=side), f)


GDB = (
    """set auto-load off
set pagination off
set confirm off
set print thread-events off
set disable-randomization off
set debuginfod enabled off
handle SIGPIPE nostop noprint pass
catch load libgraphwarrust.so
run
delete
python
"""
    + inspect.getsource(monitor)
    + "\nmonitor()\nend\n"
)


def launch(wd, expr):
    cfg = dict(
        scenario="exit_recreate_midmatch",
        matches=1,
        turn_mode="sim",
        soldiers=2,
        bot_tier=0,
        fire_once_before_exit=True,
        play_wait_frames=240,
        fire_expr=expr,
    )
    (wd / "probe.gd").write_text(DRIVER_GDSCRIPT)
    (wd / "monitor.gdb").write_text(GDB)
    env = dict(
        HOME=str(wd),
        PATH="/usr/bin",
        LANG="C.UTF-8",
        GW2_ID_CFG=json.dumps(cfg),
        GW2_BROKER_ADDR="off",
        GODOT_SILENCE_ROOT_WARNING="1",
        DEBUGINFOD_URLS="",
        TMPDIR=str(wd),
    )
    for key in ("CACHE", "CONFIG", "DATA"):
        env[f"XDG_{key}_HOME"] = str(wd / key)
    r = subprocess.run(
        [
            "gdb",
            "--nx",
            "--quiet",
            "--batch",
            "-x",
            "monitor.gdb",
            "--args",
            wd / "Graphwar.x86_64",
            "--main-pack",
            wd / "Graphwar.pck",
            "--headless",
            "--disable-crash-handler",
            "--max-fps",
            "60",
            "--script",
            wd / "probe.gd",
        ],
        cwd=wd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=90,
    )
    if r.returncode or "PHASE_MARK scenario_done" not in r.stdout or "SCRIPT ERROR:" in r.stdout:
        raise RuntimeError(r.stdout[-2400:])
    [replay] = (wd / "DATA").glob("godot/app_userdata/Graphwar/replays/*")
    with gzip.open(replay, "rt", encoding="utf8") as f:
        events = [json.loads(row)["event"] for row in f]
    data = json.loads((wd / "branch.json").read_text())
    return data, events


def verify(expr, data, events):
    def items(key):
        return [event[key] for event in events if key in event]

    soldiers = {e["soldier_id"] for e in items("SoldierInfo")}
    teams = {e["entity_id"]: e["team"] for e in items("TeamInfo")}
    if len(soldiers) != 4 or items("TurnModeInfo")[-1]["turn_mode"] != "SimultaneousTurns":
        raise ValueError("Incomplete room setup")
    points = items("FunctionPoints")
    paths = data["server_paths"]
    fired = sorted(e["soldier_id"] for e in items("FunctionFire"))
    if (
        len(paths) != 2
        or len(points) != 2
        or len(set(fired)) != 2
        or sorted(e["owner_id"] for e in points) != fired
        or sorted(p["owner"] for p in paths) != fired
    ):
        raise ValueError((points, fired, paths))
    [actor] = [i for i in fired if teams[i] == "Team1"]
    if expr not in {e["function"] for e in items("FunctionInfo") if e["owner_id"] == actor}:
        raise ValueError(f"missing input {expr!r}")
    for path in paths:
        owner = path["owner"]
        [p] = [e for e in points if e["owner_id"] == owner]
        if not path["length"]:
            raise ValueError(f"unexpected empty trajectory {path}")
        # Replay decimals may differ in the final digit from server memory.
        samples = [*path["start"], path["end_x"]]
        recorded = [p["start_x"], p["start_y"], p["end_x"]]
        if not all(
            math.isclose(x, y, abs_tol=1e-12, rel_tol=0) for x, y in zip(samples, recorded, strict=True)
        ):
            raise ValueError((samples, recorded))
        expected = [["0x3c4452", sid, "0x3c4640" if owner == sid else "0x3c445c"] for sid in soldiers]
        if sorted(path["comparisons"]) != sorted(expected):
            raise ValueError(path)
    [local] = [p for p in paths if p["owner"] == actor]
    if expr == "0" and len(local["inside"]) != 1:
        raise ValueError(local)
    data.update(input=expr, shooter=actor)
    return len(local["inside"]) > 1


def run(expr):
    staging = ROOT / ".agent-work"
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix="live-shooter-") as s:
        wd = Path(s)
        files = [(GODOT, "Graphwar.x86_64", ENGINE_SHA)] + [(GAME / k, k, v) for k, v in FILES.items()]
        for src, filename, digest in files:
            local = Path(shutil.copy(src, wd / filename))
            if hashlib.sha256(local.read_bytes()).hexdigest() != digest:
                raise ValueError(filename)
        data, events = launch(wd, expr)
    reentered = verify(expr, data, events)
    print(json.dumps(data, separators=(",", ":")), flush=True)
    return reentered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Use a private network namespace with only loopback enabled")
    run("0")
    # Random obstacles can cut off a shot. Keep every case in the output.
    repeats = [run(SINE), run(SINE)]
    if not any(repeats):
        raise SystemExit("Neither random map showed re-entry. Check endpoints before repeating.")


if __name__ == "__main__":
    main()
