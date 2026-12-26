#!/usr/bin/env python3
"""Watch screenshot control loads and stores in the Linux frame prologue.

Run both binaries up to the first button_rx read, including the no-writer
video gates. No button, client tick, video encoding or Godot object runs.
Each case starts from fresh synthetic fields. 'rearm' is a diagnostic write
during clear(), not evidence of reentry on a real engine.

--previous checks the old snapshot and restore sequence as a negative control.
--player compares callbacks, final state and all stores (field, width, value
and order relative to callbacks). Report load differences separately. Use
--exact-reads to additionally require the same complete access sequence,
including the original video gates, irrespective of compiler or features.
"""

import argparse
import struct
from pathlib import Path
from typing import NamedTuple

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from player_machine import IP
from screenshot_lifetime import Control, Probe, compare, equal


class Frame(NamedTuple):
    name: str
    count: int | None = None
    wait: int = 0
    nanos: int | None = None
    summary: int = 0


# If present, the deadline is (5, nanos). The clock always returns (5, 1).
FRAMES = (
    Frame("idle"),
    Frame("countdown", 1),
    Frame("waiting", 0, 1),
    Frame("save", 0),
    Frame("equal", nanos=1),
    Frame("expired", nanos=0),
    Frame("count-expired", 2, 1, 0),
    Frame("rearm", 2, 1, 0),
    Frame("summary-gate", 1, summary=1),
)
# Include adjacent fields copied into RootControlState and the encoder niche.
FIELDS = {
    0xC8: ("tag", 4),
    0xCC: ("count", 4),
    0xD0: ("sec", 8),
    0xD8: ("ns", 4),
    0x1FC: ("end", 4),
    0x202: ("summary", 1),
    0x203: ("wait", 1),
    0x204: ("mode", 1),
    0x205: ("last", 1),
}


class Watch(Probe):
    def __init__(self, path=None):
        super().__init__(path)
        self.writer = self.hi != self.root
        self.fields = {self.hi + k: v for k, v in FIELDS.items()}
        if self.writer:
            self.fields[self.root + 0xC8] = ("writer", 8)
        if self.original:
            rx = self.root + 0x90
            self.m.uc.hook_add(UC_HOOK_MEM_READ, self.stop, begin=rx, end=rx)
        self.m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            self.access,
            begin=self.root,
            end=self.root + 0x17FF,
        )
        self.m.uc.ctl_flush_tb()

    def stop(self, u, *args):
        pc = u.reg_read(IP)
        if self.original:
            if pc == 0x3A619C:
                # screenshot_lifetime normally stops here, before the video gates.
                self.gate = len(self.ops)
                return
            equal(pc, 0x3A6A16, "reference button_rx")
            equal(
                args[:3], (UC_MEM_READ, self.root + 0x90, 4), "reference receiver read"
            )
        super().stop(u, *args)
        self.trace.append(f"{pc:#x} +0x90 Rbutton_rx/{args[2]} (stop)")

    def access(self, u, kind, addr, width, value, _):
        # Hook the entire root so a wider access starting before a field cannot
        # slip past a one-byte hook. Report each transfer once at its start.
        if not any(
            addr < a + n and a < addr + width for a, (_, n) in self.fields.items()
        ):
            return
        name = self.fields.get(addr, (f"root+{addr - self.root:#x}",))[0]
        if kind == UC_MEM_READ:
            value = int.from_bytes(self.m.rd(addr, width), "little")
            token = f"R{name}/{width}"
        else:
            value &= (1 << (width * 8)) - 1
            # Different Rust Instant niches. Normalize only an exact None store.
            logical = (
                "None" if (name, width, value) == ("ns", 4, self.ns_none) else value
            )
            token = f"W{name}/{width}={logical}"
        self.ops.append(token)
        self.trace.append(
            f"{u.reg_read(IP):#x} +{addr - self.root:#x} {token} raw={value:#x}"
        )

    def record(self, *call):
        self.ops.append("@" + call[0])
        self.trace.append(str(call))
        super().record(*call)
        if self.case.name == "rearm" and call[0] == "clear":
            # The host writes a new countdown after the first decrement.
            # Machine.wr() is outside the guest memory access hook.
            equal(self.control(), Control(1, 1, (5, 0)), "before injected rearm")
            self.m.wr(self.hi + 0xC8, struct.pack("<II", 1, 7))
            self.trace.append("host injects Some(7)")

    def sample(self, case):
        self.case = case
        self.reset()
        self.ops, self.trace, self.gate = [], [], None
        # Distinct stale payloads make reads of absent options visible.
        present = case.count is not None
        count = case.count if present else 0xABCDEF
        ns = self.ns_none if case.nanos is None else case.nanos
        self.m.wr(self.hi + 0xC8, struct.pack("<IIQI", present, count, 5, ns))
        self.m.wr(self.hi + 0x202, bytes([case.summary, case.wait]))
        row = self.step((5, 1))
        equal(
            self.m.rd(self.hi + 0x202, 4),
            bytes([case.summary, case.wait, 4, 4]),
            case.name,
        )
        return row


SAVE = """@viewport @texture @image @release @dir @system @os @mkdir @system @png
          @system @os @os @clear @debug @release @instant Wsec/8=8 Wns/4=1 @enable"""
EXPIRE = "@clear @refresh Wns/4=None"


def reference_ops(case):
    """Trace through the screenshot prefix, then through both no-writer gates."""
    prefix = {
        "idle": "Rsummary/1 Rtag/1 Rns/4",
        "countdown": "Rsummary/1 Rtag/1 Rcount/4 Wcount/4=0 Rns/4",
        "waiting": "Rsummary/1 Rtag/1 Rcount/4 Rwait/1 Rns/4",
        "save": f"Rsummary/1 Rtag/1 Rcount/4 Rwait/1 {SAVE} Wtag/4=0 Rns/4 Rsec/8 @instant",
        "equal": "Rsummary/1 Rtag/1 Rns/4 Rsec/8 @instant",
        "expired": f"Rsummary/1 Rtag/1 Rns/4 Rsec/8 @instant {EXPIRE}",
        "count-expired": f"Rsummary/1 Rtag/1 Rcount/4 Wcount/4=1 Rns/4 Rsec/8 @instant {EXPIRE}",
        "summary-gate": "Rsummary/1 Rns/4",
    }["count-expired" if case.name == "rearm" else case.name]
    gates = ["Rtag/4"]
    if case.count is not None and case.name != "save":
        gates.append("Rwriter/8")
    gates.append("Rsummary/1")
    if not case.summary:
        gates.append("Rwriter/8")
    return prefix.split(), gates


def previous_ops(case, video):
    """The old process_media_capture_frame snapshot is skipped only when idle."""
    head = "Rtag/4 Rwriter/8 Rns/4" if video else "Rtag/4 Rns/4"
    if case.name == "idle":
        return head.split()
    loads = (
        "Rend/4 Rmode/2 Rsummary/1 Rcount/4 Rwait/1 Rsec/8"
        if video
        else "Rmode/2 Rsummary/1 Rwait/1 Rcount/4 Rsec/8"
    )
    body = {
        "countdown": "Wtag/4=1 Wcount/4=0",
        "waiting": "",
        "save": f"{SAVE} Rns/4 Wtag/4=0 Rsec/8 @instant",
        "equal": "Rsec/8 @instant",
        "expired": f"Rsec/8 @instant {EXPIRE}",
        "count-expired": f"Wtag/4=1 Wcount/4=1 Rsec/8 @instant {EXPIRE}",
        "summary-gate": "",
    }["count-expired" if case.name == "rearm" else case.name]
    tag = int(case.count is not None and case.name != "save")
    count = 1 if case.name in ("count-expired", "rearm", "summary-gate") else 0
    tail = f"Wsummary/1={case.summary} Wtag/4={tag} Wcount/4={count}"
    return f"{head} {loads} {body} {tail}".split()


def stores_and_calls(ops):
    return [x for x in ops if not x.startswith("R")]


def run(probe, args, reference=None, *, previous=False):
    rows = {}
    write_diff = read_diff = 0
    for case in FRAMES:
        name = case.name
        row = probe.sample(case)
        ops = probe.ops
        rows[name] = row, ops
        loads, stores = (sum(x.startswith(c) for x in ops) for c in "RW")
        print(f"{name} loads={loads} stores={stores}", *ops)
        if args.trace:
            for item in probe.trace:
                print("   ", item)
        if probe.original:
            prefix, gates = reference_ops(case)
            equal(probe.gate, len(prefix), (name, "screenshot boundary"))
            equal(ops, prefix + gates, name)
            if name == "rearm":
                equal(row.after, Control(7, 1, None), "reference kept injected rearm")
            continue
        expected, truth = reference[name]
        if previous:
            equal(len(probe.stop_pcs), 1, (name, "previous media boundary"))
            equal(ops, previous_ops(case, probe.writer), (name, "negative control"))
            if name == "rearm":
                expected = expected._replace(after=Control(1, 1, None))
        compare(row, expected, name)
        writes = stores_and_calls(ops)
        wanted = stores_and_calls(truth)
        write_diff += writes != wanted
        read_diff += [x for x in ops if x.startswith("R")] != [
            x for x in truth if x.startswith("R")
        ]
        if not previous:
            equal(writes, wanted, (name, "stores relative to calls"))
            if args.exact_reads:
                equal(ops, truth, (name, "complete sequence"))
    if not probe.original:
        print(
            "previous" if previous else "player",
            "frames",
            len(rows),
            "different store/call sequences",
            write_diff,
            "different load sequences",
            read_diff,
        )
        equal(
            write_diff, len(FRAMES) - 1 if previous else 0, "negative/positive control"
        )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--trace", action="store_true", help="include RVA, offset and raw value"
    )
    parser.add_argument(
        "--exact-reads",
        action="store_true",
        help="require exact --player load sequence too",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("asserts required")
    if args.exact_reads and not args.player:
        parser.error("--exact-reads requires --player")
    reference = run(Watch(), args)
    for path in args.previous:
        run(Watch(path), args, reference, previous=True)
    for path in args.player:
        run(Watch(path), args, reference)


if __name__ == "__main__":
    main()
