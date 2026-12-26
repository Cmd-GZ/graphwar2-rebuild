#!/usr/bin/env python3
"""Compare Linux x86-64 root field accesses during seven button invocations.

Use screenshot_lifetime's pinned ELF, layout checks and synthetic Godot endpoints.
Run the real dispatch in Campaign mode with no screen, panel, plane or audio.
No frame, permission callback, video export, filesystem or live UI is exercised.
The payload of a None countdown is a write detector, not a game-visible value.
Access widths and order describe these builds and may change with code generation.
"""

import argparse
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from player_machine import IP
from screenshot_lifetime import COMMAND, Control, Probe, equal


PAYLOAD = 0x12345678
# The previous-checkpoint key includes U+FE0E, the next-checkpoint key does not.
NEXT, PREV = "\u23ed", "\u23ee\ufe0e"
MODE_READ = ("R", "0x204", 1, None)
ARM = ("W", "0xc8", 8, 0x100000001)
WAIT = ("W", "0x203", 1, 1)
# Name, optional request_permissions return, pinned Linux (access, PC) sequence.
# A false return means waiting for a callback, not a final denial.
CASES = (
    ("toggle_mute", None, ()),
    ("play_pause", None, ((MODE_READ, 0x3B1535),)),
    (NEXT, None, ((MODE_READ, 0x3B0BDF),)),
    (PREV, None, ((MODE_READ, 0x3B0B05),)),
    ("join_ip", None, ()),
    ("save_screenshot", 1, ((ARM, 0x3B1FF2),)),
    ("save_screenshot-pending", 0, ((ARM, 0x3B1FF2), (WAIT, 0x3B2130))),
)


def previous_accesses(accesses, video, armed):
    """Require the old reads and copy-back, not just any mismatch."""
    reads = [("R", "writer", 8, None), ("R", "0x1fc", 4, None)] if video else []
    reads.extend(
        [
            MODE_READ,
            ("R", "0x205", 1, None),
            ("R", "0x202", 2, None),
            ("R", "0xc8", 1, None),
            ("R", "0xd0", 8, None),
            ("R", "0xd8", 4, None),
        ]
    )
    # In the old build the mode came from the snapshot. Screenshot stores
    # still preceded the common summary and countdown writes on return.
    return (
        reads
        + [op for op in accesses if op[0] == "W"]
        + [
            ("W", "0x202", 1, 1),
            ("W", "0xc8", 4, int(armed)),
            ("W", "0xcc", 4, int(armed)),
        ]
    )


def run(probe, reference=None, *, previous=False, trace=False):
    m, h = probe.m, probe.hi
    video = h != probe.root
    events = []

    # Include any overlapping operand, even one starting before a watched field.
    # The writer tag precedes the shifted fields only in the video layouts.
    def watch(u, kind, address, size, value, _):
        off = address - h
        writer = address - (probe.root + 0xC8)
        if video and writer < 8 and writer + size > 0:
            slot = "writer" if not writer else f"writer{writer:+d}"
        elif (off < 0xE0 and off + size > 0xC8) or (off < 0x206 and off + size > 0x1FC):
            slot = hex(off)
        else:
            return
        if kind == UC_MEM_READ:
            op = ("R", slot, size, None)
        else:
            op = ("W", slot, size, value & ((1 << (size * 8)) - 1))
        events.append((op, u.reg_read(IP)))

    m.uc.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
        watch,
        begin=probe.root,
        end=probe.root + 0x17FF,
    )
    m.uc.ctl_flush_tb()
    role = "reference" if probe.original else "previous" if previous else "player"
    print(role, "button", hex(probe.button), "root shift", hex(h - probe.root))
    samples = {}
    for name, permit, pinned in CASES:
        armed = permit is not None
        command = COMMAND if armed else name.encode()
        probe.reset(screen=False, plane=False, panel=False)
        m.wr(h + 0x204, b"\1\4")  # Campaign and previous state
        m.wr(h + 0xCC, pack("<I", PAYLOAD))
        m.wr(h + 0x1FC, pack("<I", 0xFEED))
        m.wr(h + 0x202, b"\1")
        probe.permit = permit if armed else 1
        probe.calls = []
        m.wr(probe.command, command)
        events.clear()
        try:
            m.invoke(probe.button, probe.root, probe.command, len(command))
        except Exception:
            print(role, name, "stopped at", hex(m.uc.reg_read(IP)), events, probe.calls)
            raise
        accesses = [op for op, _ in events]
        payload = m.u32(h + 0xCC)
        calls, after, logs = probe.calls, probe.control(), probe.logs()
        if trace:
            print(role, name, "payload", hex(payload), "after", after, calls, logs)
            for (kind, slot, size, value), pc in events:
                print(
                    " ", hex(pc), kind, slot, size, "" if value is None else hex(value)
                )
        where = (role, name)
        if probe.original:
            equal(tuple(events), pinned, (where, "accesses and PCs"))
            ready = Control(1, 0, None)
            expected = [(("permission", permit), ready)] if armed else []
            if permit == 0:
                expected.append((("system",), ready))
            equal(calls, expected, (where, "permission ordering"))
            equal(after, Control(1 if armed else None, int(permit == 0), None), where)
            equal(payload, 1 if armed else PAYLOAD, (where, "countdown payload"))
            equal(len(logs), int(permit == 0), (where, "logs"))
        else:
            wanted, residue, *state = reference[name]
            if previous:
                wanted = previous_accesses(wanted, video, armed)
                residue = int(armed)
            equal(accesses, wanted, (where, "field accesses"))
            equal(payload, residue, (where, "countdown payload"))
            equal([calls, after, logs], state, (where, "calls, state and logs"))
        samples[name] = accesses, payload, calls, after, logs
    print(
        role,
        len(samples),
        "cases:",
        "old snapshot reproduced" if previous else "matched",
    )
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="unstripped release player to match strictly (repeatable)",
    )
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="unstripped player with the previous snapshot behavior (repeatable)",
    )
    parser.add_argument(
        "--trace", action="store_true", help="print PCs, accesses and control state"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("asserts required")
    reference = run(Probe(), trace=args.trace)
    for path in args.previous:
        run(Probe(path), reference, previous=True, trace=args.trace)
    for path in args.player:
        run(Probe(path), reference, trace=args.trace)


if __name__ == "__main__":
    main()
