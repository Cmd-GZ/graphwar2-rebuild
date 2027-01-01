#!/usr/bin/env python3
"""Check player callback samples. By default every observed event must match."""
import argparse
import json
from pathlib import Path

from player_profile_scene import profile

# These values drive the scene. Each callback, disk image and icon count is also
# checked against the Linux run, including the missing keys and locked preview.
ACTIONS = [
    ("ok", "name", "OKΩ"), ("ok", "pink", "pink"),
    ("ok", "cat_eyes", "cat_eyes"), ("ok", "crown", "crown"),
    ("fail", "name", "失败"), ("fail", "pink", "green"),
    ("fail", "cat_eyes", "blue_eyes"), ("fail", "crown", "mohawk"),
    ("reopen", "name", "恢复"), ("missing", "pink", "unknown_skin"),
    ("missing", "cat_eyes", "unknown_face"), ("missing", "crown", "unknown_hat"),
    ("restore", "pink", "blue"), ("pending", "pink", "red"),
    ("pending", "name", "预览"),
]
KIND = {"name": "name", "pink": "skin", "cat_eyes": "face", "crown": "hat"}
DEFAULTS = ["yellow", "regular_eyes", "soldier_helmet"]
SAVE = ("save", "open", "failed", "opened", "store", "close", "save-end")
REFRESH = ("refresh", "box", "icon", "refresh-end")


def expected(previous):
    """Model the exact sampled states, without dropping Node or loader events."""
    rows, actions = [], []
    fields = ["初始", *DEFAULTS, *DEFAULTS]
    disk = profile(fields[0])
    background = DEFAULTS[0]
    count = 0
    unlocked = 1
    for i, (stage, button, value) in enumerate([("load", "", ""), *ACTIONS]):
        kind = KIND[button] if i else "load"
        if i == 14:
            # purchase_pending changes the saved values, retaining the preview.
            fields[1:4] = DEFAULTS
            unlocked = 0
            count += 1
        events = []

        def emit(key, times=1):
            screen = -int(kind != "name" and (not i or key not in ("enter", "exit", "redraw")))
            config = -int(key in SAVE or key in ("set", "set-end"))
            loader = int(not previous and (not i or key in REFRESH))
            events.append([key, [screen, config, loader], count, fields.copy(), unlocked, times])

        emit("enter")
        if kind == "name":
            emit("root")
            fields[0] = value
        elif i:
            if previous:
                emit("node")
            emit("set")
            index = ("skin", "face", "hat").index(kind)
            if unlocked:
                fields[1 + index] = value
        if i and (kind == "name" or unlocked):
            emit("save")
            emit("open")
            if stage == "fail":
                disk = None
                emit("failed")
            else:
                disk = profile(*fields[:4])
                for key in ("opened", "store", "close"):
                    emit(key)
            emit("save-end")
        if i:
            count += 1
            if kind != "name":
                fields[4 + index] = value
                emit("set-end")
                if kind == "skin":
                    if not previous:
                        emit("node")
                    emit("root")
        if kind in ("load", "skin"):
            emit("refresh")
            if stage != "missing":
                background = fields[4]
                for n in (15, 27):
                    emit("box")
                    emit("icon", n)
            emit("refresh-end")
        emit("exit")
        if i:
            emit("redraw")
            rows.append([stage, button, value, fields[0], background, 42, 42, disk])
        actions.append(dict(k=kind, events=events))
    return rows, actions


def equal(where, actual, want):
    if actual != want:
        raise ValueError(f"{where}: got {actual!r}, expected {want!r}")


def validate(original, player, previous=False, *, normal_only=False):
    for label, actual, old in (("original", original, False), ("player", player, previous)):
        rows, actions = actual
        samples, plan = expected(old)
        if normal_only:
            samples, plan = samples[:4], plan[:5]
        equal(f"{label} UI count", len(rows), 4 if normal_only else 15)
        equal(f"{label} callback count", len(actions), 5 if normal_only else 16)
        for i, (row, want) in enumerate(zip(rows, samples, strict=True), 1):
            equal(f"{label} UI {i}", row, want)
        for i, (action, want) in enumerate(zip(actions, plan, strict=True)):
            at = f"{label} callback {i} ({want['k']})"
            equal(at, action["k"], want["k"])
            equal(at, [e[0] for e in action["events"]], [e[0] for e in want["events"]])
            for j, (event, target) in enumerate(zip(action["events"], want["events"], strict=True)):
                equal(f"{at} event {j} ({target[0]})", event, target)
    equal("paired scene samples", original[0], player[0])
    if previous:
        if original[1] == player[1]:
            raise ValueError("Negative control must differ from Linux")
        return "Confirmed the previous loader and Node order differences"
    equal("paired callback traces", original[1], player[1])
    return "Matched Linux callback order, profile state and controller/config/loader borrows"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("player", type=Path)
    parser.add_argument("--normal-only", action="store_true", help="expect just the four normal profile changes")
    parser.add_argument("--previous", action="store_true", help="expect both known differences")
    args = parser.parse_args()
    print(validate(*(json.loads(p.read_text(encoding="utf-8")) for p in (args.original, args.player)),
                   previous=args.previous, normal_only=args.normal_only))
