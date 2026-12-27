#!/usr/bin/env python3
"""Track per-event JSON ownership through recorder append, newline and free."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE

from replay_storage_pair import DI, DX, IP, SI, SP, Recorder, check

ROWS = (
    ("x", 5),
    ("甲\x00\\\n𐀀", 3),
    ("\x00" * 28, 991),
    ("\r", 3),
    ('"' * 31, 4294967295),
)


def line(name, tick):
    return json.dumps(
        {"event": {"NameInfo": {"entity_id": 42, "name": name}}, "tick": tick},
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()


class Text(Recorder):
    def __init__(self, path):
        self.copied = {}
        self.end = None
        self.history = []
        super().__init__(path)
        grow, free = (self.one("__rustc::__rust_" + s) for s in ("realloc", "dealloc"))
        resize, release = self.hooks[grow], self.hooks[free]

        def resized(u):
            a, n = u.reg_read(DI), u.reg_read(SI)
            dst = resize(u)
            if self.end == a + n:
                self.history.append(("grow", n))
                self.end = dst + n
            return dst

        def freed(u):
            p = u.reg_read(DI)
            if p in self.copied:
                size = u.reg_read(SI)
                idx, data = self.copied.pop(p)
                check(
                    self.rd(p, len(data)) == data and self.blocks[p] == (size, 1),
                    "line mutated",
                )
                self.history.append(("free", idx, size, self.rq(u.reg_read(SP))))
            return release(u)

        def write(u, _, addr, size, value, data):
            if addr == self.end:
                check(size == 1 and value == 10, "not LF")
                idx = sum(op[0] == "LF" for op in self.history)
                prefix = b"\n".join(LINES[: idx + 1])
                check(
                    self.rd(addr - len(prefix), len(prefix)) == prefix,
                    "output before LF",
                )
                self.history.append(("LF", u.reg_read(IP)))
                self.end = None

        self.hooks[grow], self.hooks[free] = resized, freed
        self.uc.hook_add(UC_HOOK_MEM_WRITE, write)
        self.uc.ctl_flush_tb()

    def host(self, u, name):
        if name in ("memcpy", "memmove"):
            a, b, n = (u.reg_read(r) for r in (DI, SI, DX))
            if n > 8 and self.rd(b, 8) == b'{"event"':
                idx = sum(op[0] == "copy" for op in self.history)
                data = self.rd(b, n)
                check(
                    self.end is None and b in self.blocks and b not in self.copied,
                    "line source",
                )
                check(data == LINES[idx], ("serialized event", idx, data))
                check(self.blocks[b] == (CAPS[idx], 1), ("source allocation", idx))
                self.copied[b] = idx, data
                self.end = a + n
                self.history.append(("copy", idx, len(data), self.rq(u.reg_read(SP))))
        return super().host(u, name)


LINES = [line(*row) for row in ROWS]
CAPS = [128, 128, 256, 128, 256]
PLAIN = b"".join(data + b"\n" for data in LINES)


def schedule(history, old):
    events = []
    for idx, data in enumerate(LINES):
        events.append(("copy", idx, len(data)))
        release = ("free", idx, CAPS[idx])
        if old:
            events.append(release)
        if not idx:
            events.append(("grow", len(data)))
        events.append(("LF",))
        if not old:
            events.append(release)
    actual = [row if row[0] == "grow" else row[:-1] for row in history]
    check(actual == events, ("event order", actual, events))


def exercise(path, old=False, negative=False, corrupt=False):
    m = Text(path)
    if corrupt:
        check(path is None and m.rd(0x3D5A96, 1) == b"\n", "expected LF immediate")
        m.wr(0x3D5A96, b"\r")
        m.uc.ctl_flush_tb()
    for name, tick in ROWS:
        m.step(name, tick)
    row = m.step("save")
    check(row["outcome"] == "return" and row["payload"] is not None, "no store")
    check(not m.copied and m.end is None, "pending release or newline")
    check(m.plain == PLAIN and len(PLAIN) == 556, "JSONL")
    schedule(m.history, old)
    pcs = {}
    for event in m.history:
        if event[0] != "grow":
            check(pcs.setdefault(event[0], event[-1]) == event[-1], "multiple sites")
    if not path:
        check(pcs == {"copy": 0x3D5A76, "LF": 0x3D5A92, "free": 0x3D5AB9}, pcs)
    print(
        "return sites and LF store",
        {k: hex(v) for k, v in pcs.items()},
        "free before LF" if old else "free after LF",
    )
    if negative:
        try:
            schedule(m.history, not old)
        except AssertionError as exc:
            check(exc.args[0][0] == "event order", exc)
        else:
            raise AssertionError("reversed release accepted")
    return row["payload"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    payload = exercise(None, negative=args.negative)
    if args.negative:
        try:
            exercise(None, corrupt=True)
        except AssertionError as exc:
            check(exc.args == ("not LF",), exc)
        else:
            raise AssertionError("CR accepted")
    for old, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            check(exercise(path, old, args.negative) == payload, "different gzip bytes")
    print(
        "PASS",
        len(ROWS),
        "lines",
        len(PLAIN),
        "plain bytes",
        sha256(PLAIN).hexdigest(),
        len(payload),
        "gzip bytes",
        sha256(payload).hexdigest(),
    )


if __name__ == "__main__":
    main()
