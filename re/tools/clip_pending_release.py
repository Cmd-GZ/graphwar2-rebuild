"""Track failure of a synthetic clip with a pending screenshot across real callbacks.

Linux x86-64, process prefix + save_screenshot + permission response.
Use a virtual viewport, replay panel, clock and encoder. No media files or OS
requests. Keep the same guest root from the button to the final idle frame.
"""

import argparse
from collections import Counter
import hashlib
from itertools import product
import json
from pathlib import Path
from unittest.mock import patch

from linux_oracle import REF_DIR, SHA256, emu
from media_feedback import Flow, Case
from media_logger_owner import Ownership
from player_machine import player_elf_machines
from recording_access import Watch
from screenshot_lifetime import MASK, Control, equal


class Clip(Flow):
    def record(self, *call):
        if call[0] in ("add", "save", "drop"):
            self.access.event(call[0])
        super().record(*call)


def sequence(panel, reply, late):
    """The guest button handler arms a countdown, then recording ends while waiting."""
    yield "arm", "ask", Control(1, 1, None)
    clip_due = (103, 99) if panel else None
    yield "clip", (100, 99), Control(0, 1, clip_due)
    yield "edge", (103, 99), Control(0, 1, clip_due)
    if late:
        yield "expired", (103, 100), Control(0, 1, None)
    yield "callback", reply, Control(0, 0, None if late else clip_due)
    # In the early sequence the old deadline has passed when this step starts.
    now = (103, 101) if late else (103, 100)
    due = (now[0] + 3, now[1])
    yield "png", now, Control(None, 0, due)
    yield "new-edge", due, Control(None, 0, due)
    yield "done", (due[0], due[1] + 1), Control(None, 0, None)
    yield "idle", (110, 0), Control(None, 0, None)


def release_check(phase, writer, accesses, previous):
    empty = "absent"
    hits = [("Rwriter/8", empty)]
    gate, add = ("Rwriter/8", 0), ("@add", None)
    order = [gate, add, gate] if previous else [gate, gate, add]
    expected = {
        "arm": [],
        "clip": order + [("@save", None), ("@drop", None), ("Wwriter/8", empty)],
        "edge": hits if previous else hits * 2,
        "expired": hits if previous else hits * 2,
        "callback": [],
    }.get(phase, hits)
    equal(accesses, expected, (phase, "writer gates"))
    equal(writer, phase == "arm", (phase, "writer present"))


def evidence(path, previous=False, trace=False):
    p = Clip(path, False)
    assert p.video
    p.direct = True  # synthetic io::ErrorKind::NotFound for both sides
    m = p.m
    watch, owner = Watch(m, p.root, p.ns_none), Ownership(m, p.logger)
    p.access = watch
    absent = (1 << 63) if p.original else MASK
    results, calls, reads, writes = [], Counter(), Counter(), Counter()
    for case in product((True, False), ("deny", "grant"), (False, True), (False, True)):
        panel, reply, late, png_error = case
        # Use the usual host initializer without running its one-shot frame.
        with patch.object(p, "step") as prepare:
            p.run(Case(str(case), "clip", fail=True, panel=panel))
            prepare.assert_called_once()
        equal(m.rq(p.root + 0xC8), 0, "writer installed")
        previous_logs = ()
        for phase, op, control in sequence(panel, reply, late):
            p.copied = p.png = p.source = None
            p.error = 13 if png_error else 0
            watch.clear()
            owner.start()
            row = p.step(op)
            equal(row.after, control, (case, phase, "post"))
            equal(row.logs[: len(previous_logs)], previous_logs, "cumulative log")
            previous_logs = row.logs
            events = [call[0] for call, *_ in row.calls]
            calls.update(events)
            equal(
                (m.rq(p.backend + 16), m.rq(p.audio + 16)), (0, 0), "outstanding loan"
            )
            assert m.rd(p.hi + 0x202, 1) == b"\x00"
            assert m.u32(p.hi + 0x1FC) == 105
            accesses = []
            for kind, value, _ in watch.samples:
                if kind.startswith("@"):
                    accesses.append((kind, value))
                    continue
                if "writer" not in kind:
                    continue
                accesses.append((kind, "absent" if value == absent else value))
                if kind.startswith("R"):
                    reads[phase] += 1
                else:
                    writes[phase] += 1
            release_check(phase, m.rq(p.root + 0xC8) != absent, accesses, previous)
            if phase in ("arm", "callback"):
                equal(
                    [e[1:] for e in owner.events],
                    [(16, 3, 0, MASK), (16, 3, MASK, 0)],
                    (case, phase, "log"),
                )
            else:
                owner.check(
                    phase, phase in ("clip", "png"), previous, original=p.original
                )
            if phase == "clip":
                assert p.direct and " = Err(Kind(NotFound))." in row.logs[-1]
                equal(
                    row.calls[events.index("bus_mute")][0],
                    ("bus_mute", 0),
                    "clear hidden mute",
                )
                assert (
                    events.index("save")
                    < events.index("drop")
                    < events.index("bus_mute")
                )
                if panel:
                    assert (
                        events.index("drop")
                        < events.index("error-mp4")
                        < events.index("enable")
                    )
            if phase == "png":
                equal(
                    events.count("error-png"),
                    int(png_error and panel),
                    "PNG failure text",
                )
                assert "refresh" not in events, (
                    "old expiration must not clear new feedback"
                )
            counts = {
                "save": phase == "clip",
                "drop": phase == "clip",
                "bus_mute": phase == "clip",
                "add": phase == "clip",
                "enable": panel and phase in ("clip", "png"),
                "png": phase == "png",
                "refresh": panel and phase in ("done", "expired"),
            }
            for key, hit in counts.items():
                equal(events.count(key), int(hit), (case, phase, key))
            if trace:
                print(case, phase, row.after, events, watch.all)
            results.append((case, phase, row))
    digest = hashlib.sha256(
        json.dumps(results, separators=(",", ":")).encode()
    ).hexdigest()
    print(
        "rows",
        len(results),
        "calls",
        sum(calls.values()),
        "reads",
        dict(reads),
        "writes",
        dict(writes),
        "digest",
        digest,
    )
    equal((len(results), sum(calls.values())), (136, 928), "suite size")
    return results


def controls():
    gate, add = ("Rwriter/8", 0), ("@add", None)
    for phase, writer, accesses in (
        ("edge", False, [("Rwriter/8", "absent")]),
        (
            "clip",
            False,
            [
                gate,
                add,
                gate,
                ("@save", None),
                ("@drop", None),
                ("Wwriter/8", "absent"),
            ],
        ),
        ("png", True, [("Rwriter/8", "absent")]),
    ):
        try:
            release_check(phase, writer, accesses, False)
        except AssertionError:
            continue
        raise AssertionError(("control accepted", phase))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    if args.previous or args.player:
        assert set(player_elf_machines(args.previous, args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("reference", SHA256)
    ref = evidence(None, trace=args.trace)
    for path in args.previous + args.player:
        print(
            "previous" if path in args.previous else "player",
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        got = evidence(path, path in args.previous, args.trace)
        for expected, actual in zip(ref, got, strict=True):
            equal(actual, expected, expected[:2])
    controls()
    print("PASS 16 sequences and 3 trace controls")


if __name__ == "__main__":
    main()
