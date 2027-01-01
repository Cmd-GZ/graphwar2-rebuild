#!/usr/bin/env python3
"""Observe triangle rejections in a private debug selftest on Linux.

Run inside a loopback-only namespace with --client DIR --server FILE. Add
--watch for the pinned engine, an isolated observer and explicit group starts.
Never use this diagnostic in place of the regular, uninstrumented audit.
Both modes fail on a rejection, even if the group counts pass and Godot exits 0.
"""

import argparse
import hashlib
import json
import math
import struct
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time

from godot_expected import ANSI, verify_import
from godot_pair import GODOT, REPO_ROOT
from self_audit_live import (
    POLYGON_ERROR,
    _polygon_errors,
    _selftest_groups,
    _stage_godot_repo_links,
    verify_selftest,
)

RUNNER = "tools/selftest_runner.gd"
TEST = "tools/selftest.gd"
LIBRARY = "libgw2_rebuild.so"
START = """\tvar go := OS.get_environment("GW2_GO")
\tFileAccess.open(go + ".ready", FileAccess.WRITE).close()
\twhile not FileAccess.file_exists(go):
\t\tawait process_frame
"""
STOP = """\tif is_instance_valid(main_root):
\t\tpush_error("Main scene still active at the observation barrier")
\tFileAccess.open(go + ".drain", FileAccess.WRITE).close()
\twhile not FileAccess.file_exists(go + ".leave"):
\t\tawait process_frame
"""
GROUP = '\tprint("@@C35_BEGIN ", name)\n'


def insert_once(text, anchor, addition):
    if text.count(anchor) != 1 or addition in text:
        raise ValueError("selftest observation anchor changed")
    return text.replace(anchor, addition + anchor)


def instrument(staged):
    # Only touch the staged test scripts. Both barriers are outside the scene.
    runner = staged / RUNNER
    text = insert_once(runner.read_text(), "\tprepare_window(root)\n", START)
    runner.write_text(insert_once(text, "\tquit(code)\n", STOP))
    test = staged / TEST
    test.write_text(insert_once(test.read_text(), "\t_group = name\n", GROUP))


def group_windows(log, script):
    """Printed group intervals only. The draw can belong to a longer-lived effect."""
    starts, windows, active = [], [], None
    for n, line in enumerate(log.splitlines(), 1):
        if line.startswith("@@C35_BEGIN "):
            if active:
                raise ValueError("nested group")
            active = line.removeprefix("@@C35_BEGIN ")
            starts.append((active, n))
        elif line.startswith("@@SELFTEST_GROUP "):
            if not active or line.split()[1:2] != [active]:
                raise ValueError("mismatched group end")
            windows.append(dict(name=active, begin=starts[-1][1], end=n))
            active = None
    if active or [s[0] for s in starts] != list(_selftest_groups(script)):
        raise ValueError("incomplete or reordered group intervals")
    return windows


def validate_snapshot(capture, *, start):
    counters = ("frames", "draws", "submissions", "openDraws", "openCalls")
    if not isinstance(capture, dict) or set(capture) != {*counters, "rows"}:
        raise ValueError("incomplete observation barrier")
    if not isinstance(capture["rows"], list) or any(type(capture[k]) is not int for k in counters):
        raise ValueError("bad observation counters")
    if capture["openCalls"] or capture["openDraws"]:
        raise ValueError("open polygon or drawer at observation barrier")
    if start:
        if any(capture.values()):
            raise ValueError("observer not idle before scene creation")
    elif min(capture["frames"], capture["draws"], capture["submissions"]) <= 0:
        raise ValueError("missing observation window")


def triangle(words):
    return (
        isinstance(words, list)
        and len(words) == 6
        and all(type(x) is int and 0 <= x < 2**32 for x in words)
    )


# Match the frame vocabulary emitted by replay_polygons.redactAddr.
_OBSERVER_FRAME = re.compile(
    r"null|unmapped|unknown|(?:anonymous|other-file|frida-agent|libc\.so\.6|"
    r"libgw2_rebuild\.so|libgraphwarrust\.so|Godot_v4\.7\.2-stable_linux\.x86_64|"
    r"Graphwar\.x86_64)\+0x[0-9a-fA-F]{1,16}"
)


def rejected_rows(capture):
    """Report raw reject-side observations even if no draw could be verified."""
    rows = capture.get("rows") if isinstance(capture, dict) else None
    if not isinstance(rows, list):
        return None
    total, first = 0, []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("event") != "reject":
            continue
        total += 1
        if len(first) == 8:
            continue
        item, actual = row.get("item"), row.get("actual")
        item = item if isinstance(item, dict) else {}
        kind = item.get("kind")
        note = dict(row=index, kind=kind if kind in ("effect", "arrow", "other", "unpaired") else None)
        count = row.get("vertexCount")
        if type(count) is int and 0 <= count < 2**53:
            note["vertexCount"] = count
        if triangle(actual):
            note["actual"] = actual
            # Never infer an owner from matching coordinates alone.
            if triangle(item.get("words")):
                note["sameWords"] = actual == item["words"]
        for key in ("threadId", "currentSubmission", "drawerFrame", "drawerDraw"):
            val = row.get(key)
            if type(val) is int and 0 <= val < 2**53:
                note[key] = val
        for key in ("currentKind", "drawerKind"):
            val = row.get(key)
            if val in ("effect", "arrow", "draw", "other", "unpaired"):
                note[key] = val
        bt = row.get("backtrace")
        if isinstance(bt, list) and all(isinstance(f, str) and _OBSERVER_FRAME.fullmatch(f) for f in bt[:12]):
            note["backtrace"] = bt[:12]
        first.append(note)
    return dict(count=total, first=first)


def validate_capture(capture, log, polygons):
    validate_snapshot(capture, start=False)
    seen = {}
    for row in capture["rows"]:
        item = row["item"]
        if row["event"] not in ("sample", "reject") or item["kind"] not in ("effect", "arrow"):
            raise ValueError("unrecognized polygon or unpaired rejection")
        if row["event"] == "reject" and not triangle(row.get("actual")):
            raise ValueError("missing triangle coordinates")
        if any(type(item[key]) is not int for key in ("frame", "ordinal", "draw", "submission")):
            raise ValueError("bad submission counters")
        if not (
            0 <= item["frame"] <= capture["frames"]
            and 0 < item["ordinal"] <= item["submission"] <= capture["submissions"]
            and 0 < item["draw"] <= capture["draws"]
        ):
            raise ValueError("polygon outside observation window")
        # The first draw of a kind can be rejected and reported twice.
        if row["event"] == "sample":
            seen[item["kind"]] = item
        else:
            first = seen.get(item["kind"])
            if first is None or first["submission"] > item["submission"]:
                raise ValueError("rejection without a preceding sample")
            if first["submission"] == item["submission"] and first != item:
                raise ValueError("sample differs from rejected draw")
    return polygons.check_trace(capture["rows"], log.count(POLYGON_ERROR), both=True)


def isolated(home, server):
    for sub in ("data", "config", "cache", "pictures"):
        (home / sub).mkdir(parents=True)
    (home / "config/user-dirs.dirs").write_text(f'XDG_PICTURES_DIR="{home}/pictures"\n')
    env = {key: val for key, val in os.environ.items() if not key.startswith("GW2_")}
    env.update(
        HOME=str(home),
        XDG_DATA_HOME=str(home / "data"),
        XDG_CONFIG_HOME=str(home / "config"),
        XDG_CACHE_HOME=str(home / "cache"),
        GW2_NET_SERVER=str(server),
        GW2_SERVE_MATCH=str(server),
        GW2_SNAPSHOT=str(REPO_ROOT / ".reference/replays/gw2-replays-snapshot/replays"),
        GW2_BROKER_ADDR="off",
        GW2_CAPTURE_TEST_DIR=str(home / "pictures"),
    )
    return env


def wait_for(proc, file, timeout):
    deadline = time.monotonic() + timeout
    while proc.poll() is None and time.monotonic() < deadline:
        if file.is_file():
            return
        time.sleep(0.03)
    raise RuntimeError(f"selftest did not reach {file.name}, rc={proc.poll()}")


def _redact_observer_msg(msg):
    """Keep bounded, path-free observer error context so JS hook failures are actionable."""
    if not isinstance(msg, dict):
        return dict(type="unknown")
    kind = msg.get("type")
    out = dict(type=kind if kind in ("error", "send", "log") else "unknown")
    line = msg.get("lineNumber")
    if type(line) is int and 0 <= line < 100000:
        out["line"] = line
    desc = msg.get("description")
    if isinstance(desc, str) and desc:
        clean = desc[:120].splitlines()[0]
        if "/" in clean or "\\" in clean:
            clean = "<path-redacted>"
        out["description"] = re.sub(r"0[xX][0-9a-fA-F]+", "<address>", clean)
    return out


def watched(command, env, staged, out, polygons):
    import frida

    go = staged.parent / "go"
    source = polygons.source(staged / LIBRARY, buffered=True)
    unexpected = []
    session = None
    capture = None
    with (
        (out / "console.log").open("xb") as log,
        subprocess.Popen(
            command,
            cwd=REPO_ROOT,
            env=dict(env, GW2_GO=str(go)),
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as proc,
    ):
        try:
            wait_for(proc, go.with_suffix(".ready"), 20)
            session = frida.attach(proc.pid)
            trace = session.create_script(source)
            trace.on("message", lambda msg, _: unexpected.append(_redact_observer_msg(msg)))
            trace.load()
            validate_snapshot(trace.exports_sync.snapshot(), start=True)
            if unexpected:
                raise ValueError(f"observer failed during setup: {unexpected[:3]}")
            go.touch()
            wait_for(proc, go.with_suffix(".drain"), 300)
            capture = trace.exports_sync.snapshot()
            (out / "capture.json").write_text(json.dumps(capture))
            go.with_suffix(".leave").touch()
            rc = proc.wait(timeout=20)
        finally:
            if session is not None:
                try:
                    session.detach()
                except Exception:
                    pass
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if unexpected:
                (out / "observer_errors.json").write_text(json.dumps(unexpected[:20], indent=2))
    if unexpected:
        raise ValueError(f"unexpected observer messages: {unexpected[:5]}")
    return rc, capture


def normal(command, env, log_path):
    with log_path.open("xb") as log:
        return subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=300,
            check=False,
        ).returncode


def analyze(rc, log, script, out, capture=None, polygons=None):
    """Retain the observation even if the strict selftest rejects the log."""
    log = ANSI.sub("", log)
    report = dict(rc=rc, watched=polygons is not None, errors=_polygon_errors(log, script))
    failures = []
    if polygons is not None:
        report["observed_rejects"] = rejected_rows(capture)
        try:
            report["windows"] = group_windows(log, script)
            rejected = validate_capture(capture, log, polygons)
            report["rejected"] = [
                dict(
                    kind=item["kind"],
                    submission=item["submission"],
                    areas=[
                        polygons.effects.signed_area(item["words"], move) for move in (False, True)
                    ],
                )
                for item in rejected
            ]
            if any(not math.isfinite(a) for item in report["rejected"] for a in item["areas"]):
                raise ValueError("non-finite triangle area")
        except (AssertionError, KeyError, TypeError, ValueError, OverflowError, struct.error) as exc:
            report.pop("rejected", None)
            report["observer_error"] = type(exc).__name__
            failures.append(f"observer verification failed ({type(exc).__name__})")
    try:
        report["coverage"] = verify_selftest(log, script)
    except ValueError:
        failures.append("strict selftest rejected the log")
    (out / "report.json").write_text(json.dumps(report, indent=2))
    if rc or report["errors"] or "ERROR:" in log:
        failures.append(f"Godot rc={rc}, polygon errors={log.count(POLYGON_ERROR)}")
    if failures:
        raise ValueError(", ".join(failures))
    return report["coverage"]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(client, server, out, work, watch):
    _stage_godot_repo_links(REPO_ROOT, REPO_ROOT / ".reference", work)
    staged = shutil.copytree(client, work / "client", ignore=shutil.ignore_patterns(".godot"))
    for script in (RUNNER, TEST):
        if (staged / script).read_bytes() != (REPO_ROOT / "client" / script).read_bytes():
            raise ValueError(f"stale {script}")
    if watch:
        import replay_polygons as polygons

        polygons.engine_only()
    inputs = dict(godot=digest(GODOT), library=digest(staged / LIBRARY), server=digest(server))
    (out / "inputs.json").write_text(json.dumps(inputs, indent=2))
    command = [GODOT, "--headless", "--path", staged]
    imp = out / "import.log"
    if normal([*command, "--import"], isolated(work / "home-import", server), imp):
        raise ValueError("Godot import failed")
    verify_import(imp.read_text(errors="replace"))
    command += ["--script", "res://" + RUNNER, "--", "--selftest"]
    env = isolated(work / "home-selftest", server)
    path = out / "console.log"
    if watch:
        instrument(staged)
        rc, capture = watched(command, env, staged, out, polygons)
        return analyze(rc, path.read_text(), staged / TEST, out, capture, polygons)
    return analyze(normal(command, env, path), path.read_text(), staged / TEST, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--client", required=True, type=Path)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if not __debug__ or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Require assertions and loopback-only isolation")
    os.umask(0o077)
    base = REPO_ROOT / ".agent-work"
    base.mkdir(exist_ok=True)
    client = args.client.resolve()
    if base.is_symlink() or base == client or client in base.parents:
        raise SystemExit("Require private, separate diagnostic storage")
    out = Path(tempfile.mkdtemp(prefix="c35-selftest-", dir=base))
    print("Private files", out, flush=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=out) as stage:
        coverage = run(client, args.server.resolve(), out, Path(stage), args.watch)
    print("Diagnostic only", coverage)


if __name__ == "__main__":
    main()
