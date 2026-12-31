#!/usr/bin/env python3
"""Replay upstream diagnostics with live client modules and a test ban list.

Each ELF, Windows or macOS guest decodes its request JSON and executes its own
dispatcher, formatters and destructors. Substitute a constant Utc::now; copy
the stdout arguments at _print and render the copy before the next dispatch.
No stream, wall clock or room thread runs. --previous expects the whole-line
diagnostics; --player expects a Utc plus at most one formatted message.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from capstone.arm64_const import ARM64_OP_IMM, ARM64_REG_X3

from ban_lookup_oracle import Server, copy_table, timeline
from connection_removed_ingress import Dispatch, HIGH, MASK, Stop
from linux_oracle import LinuxOracle, ROOT
from macos_symbols import Mach, slices
from module_container_oracle import targets
from player_machine import player_elf_machines
from remote_platforms import Platform, inputs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from windows_name_rank import B

DIRECT = {8, 9, 70}
OWNER = {32, 34, 50, 52, 54, 59, 66}
SPECIAL = DIRECT | OWNER | {4}
PREFIX = b"[2026-01-01 00:00:00.123 UTC] src/graphwar_remote_event_handler.rs:"
CALLBACKS = {
    # (Discriminant Debug, u32 Display), Windows entries are image-relative.
    "linux": (0x47F4D0, 0x92E150),
    "android": (0x3EDFA8, 0x83E6DC),
    "windows": (0x67EF0, 0x136E6E0),
    "x86_64": (0x14C140, 0x580A10),
    "arm64": (0x128E70, 0x4B7D30),
}


def rows(filename):
    return [
        json.loads(line)
        for line in (ROOT / "fixtures" / filename)
        .read_text(encoding="utf-8")
        .splitlines()
    ]


def cases():
    unhandled = [
        (r["tag"], 10, json.loads(r["event"]), line.encode(), False)
        for up, r, line in inputs()
        if up
    ]
    assert len(unhandled) == 49 and not SPECIAL.intersection(t for t, *_ in unhandled)
    labelled = []
    for row in rows("client_remote_dispatch_truth.jsonl"):
        if row.get("tag") not in SPECIAL or not row["logs"]:
            continue
        (log,) = row["logs"]
        tag = row["tag"]
        kind, *args = log["kind"].split(":")
        if tag == 4:
            assert kind == "incompatible_version_log" and not args
            suffix = ""
        else:
            assert kind == ("incorrect_id" if tag in DIRECT else "incorrect_player_id")
            caller, sent = args
            assert int(caller) == row["connection_id"]
            noun = "id" if tag in DIRECT else "player id"
            suffix = (
                f' - Client "{caller}" sent request with incorrect {noun} "{sent}".'
            )
        line = PREFIX + (log["loc"].removeprefix("line_") + suffix + "\n").encode()
        labelled.append(
            (
                tag,
                row["connection_id"],
                {row["event"]: row["payload"]},
                line,
                bool(row["setup"].get("queue_buffering")),
            )
        )
    assert Counter(t for t, *_ in labelled) == Counter([4] * 6 + list(DIRECT | OWNER))
    silent = []
    for tag, cid, evt, _, _ in labelled:
        if tag == 9:
            # Not the leader; an ID mismatch alone cannot trigger the diagnostic.
            silent.append((tag, 20, evt, None, False))
        elif tag in OWNER:
            name, body = next(iter(evt.items()))
            key = "entity_id" if "entity_id" in body else "player_id"
            silent.append((tag, cid, {name: {**body, key: 103}}, None, False))
    return unhandled + silent + labelled


def sequence(tag, staged, silent, previous, strings, busy, reason):
    ops = ["tag"]
    if tag == 4:
        ops += ["B.take"]
        if silent:
            ops += ["B.shared", "B.give"]
    if tag == 9 or tag in OWNER:
        ops += ["P.take", "P.shared" if tag == 9 else "P.unique", "P.give"]
        if tag == 9:
            ops += ["P.drop"]
    if not silent:
        ops += ["now"]
        if previous:
            ops += ["prefix"]
        if tag != 4:
            ops += ["format"]
            if previous:
                ops += ["free-prefix"]
        ops += ["stdout"]
        if previous or tag != 4:
            ops += ["free-message"]
        if previous:
            ops += ["free-time"]
    if tag == 4:
        if previous and reason:
            ops += ["reason"]
        ops += ["Q.test"]
        if busy:
            assert not staged
            return ops + ["panic"]
        ops += ["Q.unique"]
        if not previous and reason:
            ops += ["reason"]
        ops += ["buffer" if staged else "append", "Q.give", "B.drop"]
    elif tag in OWNER:
        ops += ["P.drop"]
    elif tag not in DIRECT:
        ops += ["tag"]
    return ops + ["free-input" + str(off) for off in strings]


def match(ops, *params):
    expect = sequence(*params)
    assert ops == expect, (params, ops, expect)


def arm_tables(pc, data):
    """The fourth argument of the first insert call holds the registry vtable."""
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    previous = None
    for ins in md.disasm(data, pc):
        if ins.mnemonic in ("bl", "blr", "ret", "b"):
            break
        if previous is not None and ins.mnemonic == "add":
            out, src, delta = ins.operands
            if (out.reg == src.reg == ARM64_REG_X3 and delta.type == ARM64_OP_IMM
                    and delta.shift.value == 0):
                yield previous + delta.imm
        previous = None
        if ins.mnemonic == "adrp" and ins.operands[0].reg == ARM64_REG_X3:
            previous = ins.operands[1].imm


def legacy_add(m, arm):
    match = "core::ptr::drop_in_place<core::cell::RefCell<gw2_rebuild::graphwar_ban_list::GraphwarBanList>>"
    (drop,) = {p for p, n in m.names if n == match}
    hits = []
    for p, n in m.names:
        if not n.endswith("::GraphwarModuleContainer::add_module"):
            continue
        # The old symbol omits the concrete Rc type. Read its vtable.
        data = m.rd(p, 96)
        if arm:
            hits.extend(p for table in arm_tables(p, data) if m.rq(table) == drop)
            continue
        for i in range(90):
            if data[i : i + 3] == bytes.fromhex("48 8d 0d"):
                table = p + i + 7 + unpack("<i", data[i + 3 : i + 7])[0]
                if m.rq(table) == drop:
                    hits.append(p)
    (add,) = hits
    return add


class Probe(Dispatch):
    def __init__(self, server, arch, stamp, role="player", path=None, image=None):
        super().__init__(arch, stamp, role, path, image)
        m = self.vm
        if self.mac:
            self.decode = image.one(
                "<graphwarrust::graphwar_event::GraphwarEvent>::deserialize"
            )
            add = image.one(
                "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::add_module::<graphwarrust::graphwar_ban_list::GraphwarBanList>"
            )
        elif self.windows:
            self.decode = m.method(
                ("graphwar_event", "GraphwarEvent"), "deserialize", 0x1A78C0
            )
            add = B + 0x4E970
        else:
            self.decode = m.decoder
            if path:
                hits = [
                    pc
                    for pc, n in m.names
                    if n.endswith(
                        "::add_module::<gw2_rebuild::graphwar_ban_list::GraphwarBanList>"
                    )
                ]
                (add,) = hits or [legacy_add(m, self.arm)]
            else:
                (add,) = [
                    p
                    for n, size, p, _, _ in targets("arm64" if self.arm else "x86")
                    if n == "GraphwarBanList"
                ]
        # Relocate the populated Linux reference table, then install it with the guest's own registry operation.
        reg = m.rq(self.client + 64)
        assert m.rq(reg + 16) == 0
        if not hasattr(m, "wq"):
            m.wq = lambda p, v: m.wr(p, pack("<Q", v))
        self.ban = b = copy_table(m, server)
        m.wr(b, pack("<Q", 1))
        m.wr(reg + 16, pack("<Q", MASK))
        m.invoke(add, reg + 24, b)
        m.wr(reg + 16, pack("<Q", 0))
        assert m.rq(b) == 1 and m.rq(reg + 48) == 23
        # Locate players from the original 13 dispatch.
        for who, cid in [(101, 10), (102, 20)]:
            m.wr(self.event, pack("<QII56x", HIGH + 13, who, cid))
            m.invoke(self.down, self.event, self.client, self.client + 64)
        m.invoke(self.pump, self.client + 8)
        assert self.queues() == ([], [])
        (self.players,) = [
            v
            for h in LinuxOracle.buckets(m, reg + 24, 32)
            if (v := m.rq(h + 16))
            and m.rq(v + 24) == v
            and m.rq(v + 32) == self.q
            and m.rq(v + 40) == reg
            and m.rq(v + 72) == 2
        ]
        p = self.players
        for a, n in [(b, "B"), (p, "P")]:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, (a, n), begin=a, end=a + 23)
        if self.path:
            (alloc,) = {p for p, n in m.names if n.endswith("__rustc::__rust_alloc")}
        elif self.mac:
            alloc = image.one("__rustc::__rust_alloc")
        elif self.windows:
            (alloc,) = [
                p
                for p, ns in m.text.items()
                if any(n.endswith("___rust_alloc") for n in ns)
            ]
        elif self.android:
            alloc = 0x4D93F0
        else:
            alloc = 0x528060
        if self.arm or self.mac or self.windows:
            m.uc.hook_add(UC_HOOK_CODE, self.alloc, begin=alloc, end=alloc)
        else:
            base = m.hooks[alloc]
            m.hooks[alloc] = lambda u: self.alloc(u) or base(u)
        m.uc.ctl_flush_tb()
        self.layouts = rows("event_layout_truth.jsonl")
        self.count = Counter()
        self.fmt = {}
        assert self.owners() == {101: 10, 102: 20}

    def owners(self):
        m = self.vm
        return dict(
            unpack("<II", m.rd(v, 8))
            for v in LinuxOracle.buckets(m, self.players + 48, 8)
        )

    def pending(self):
        m = self.vm
        cap, base, head, n, _, buf, k = unpack("<7Q", m.rd(self.q + 24, 56))

        def reply(p, i):
            if i == 5:
                assert m.rq(p) == HIGH + 5 and unpack("<I", m.rd(p + 8, 4))[0] == 41
                return
            assert m.rq(p) == HIGH + 6 and unpack("<I", m.rd(p + 32, 4))[0] == 42
            expected = b"You have been kicked." if i == 6 else b"Incompatible version."
            assert self.text(p + 8)[2] == expected

        assert n <= cap and k <= 1 and n <= 7
        for i in range(n):
            reply(base + 72 * ((head + i) % cap), i)
        for i in range(k):
            reply(buf + 72 * i, -1)
        return n, k

    def alloc(self, u, *_):
        if (
            self.active
            and self.tag == 4
            and tuple(u.reg_read(r) for r in self.args[:2]) == (21, 1)
        ):
            self.mark(u, "reason")

    def changed(self, u, op, p, n, v, watch):
        if not self.active:
            return
        base, name = watch
        off = p - base
        if name == "e":
            if off == 0:
                assert n == 8
                self.mark(u, "tag")
        elif name in ("Q", "P", "B"):
            v &= MASK
            if off == 0:
                assert v in (1, 2)
                self.mark(u, name + (".take" if v == 2 else ".drop"))
            elif off == 16:
                self.mark(u, name + {1: ".shared", 0: ".give", MASK: ".unique"}[v])
            elif name == "Q" and off in (48, 72):
                self.mark(u, "append" if off == 48 else "buffer")
        elif name == "Q?" and self.vm.rq(p) != MASK:
            self.mark(u, "Q.test")

    def dealloc(self, u, *_):
        if not self.active:
            return
        p, cap, align = (u.reg_read(r) for r in self.args[:3])
        if p not in self.watched:
            # WindowsRoom observes both __rust_dealloc and __rust_realloc.
            m = self.vm
            assert self.windows and self.tag == 4 and self.before == (4, 1)
            assert (cap, p, align) == (4 * 72, m.rq(self.q + 32), 8) and m.rq(
                self.q + 16
            ) == MASK
            return
        name, expected = self.watched.pop(p)
        assert align == 1 and (
            cap == expected if expected is not None else cap >= len(self.utc)
        )
        self.mark(u, "free-" + name)

    def inner(self, u, *_):
        if not self.active:
            return
        m = self.vm
        args = u.reg_read(self.args[1 if self.arm else 2])
        old = self.role == "previous"
        if old and self.ops[-1] == "now":
            self.mark(u, "prefix")
            p, n = unpack("<2Q", m.rd(m.rq(args), 16))
            assert n == len(self.utc) and m.rd(p, n) == self.utc, "expected UTC prefix"
            self.watched[p] = "time", None
            return
        self.mark(u, "format")
        if old:
            assert self.watch("prefix", self.text(m.rq(args)))
            args += 16
        if self.tag in (OWNER | DIRECT):
            first, callback, second, other = unpack("<4Q", m.rd(args, 32))
            if old:
                # The projected log matches on &self. Both integer arguments are borrowed.
                first, second = m.rq(first), m.rq(second)
            assert callback == other
            assert (
                tuple(unpack("<I", m.rd(a, 4))[0] for a in (first, second)) == self.ids
            ), (self.tag, [m.rd(v, 8).hex() for v in (first, second)], self.ids)
            kind = 1
        else:
            assert self.tag not in SPECIAL and m.rq(m.rq(args)) == self.tag, (
                "expected event discriminant"
            )
            callback = m.rq(args + 8)
            kind = 0
        callback -= B if self.windows else 0
        assert callback == self.fmt.setdefault(kind, callback)
        if not self.path:
            assert callback == CALLBACKS[self.arch][kind]

    def capture(self, u, *_):
        self.mark(u, "stdout")
        m = self.vm
        assert self.pending() == self.before
        assert m.rq(self.ban + 16) == m.rq(self.players + 16) == 0 and m.rq(
            self.q + 16
        ) == int(self.busy)
        template, args = (u.reg_read(r) for r in self.args[:2])
        if self.role == "previous":
            msg = self.text(m.rq(args))
            assert self.watch("message", msg)
            cap, _, raw = msg
            clone = m.alloc(40 + cap)
            m.wr(
                clone,
                pack("<5Q", clone + 16, m.rq(args + 8), cap, clone + 40, len(raw))
                + raw,
            )
            self.outputs.append((template, clone))
            self.ret(u)
        elif self.tag == 4:
            assert m.rd(m.rq(args), 12) == self.stamp
            clone = m.alloc(32)
            m.wr(clone, pack("<2Q", clone + 16, m.rq(args + 8)) + self.stamp)
            self.outputs.append((template, clone))
            self.ret(u)
        else:
            assert self.watch("message", self.text(m.rq(args + 16)))
            Platform.capture(self, u)

    def step(self, tag, cid, evt, line, staged, busy=False):
        m = self.vm
        self.tag = tag
        self.ops, self.sites, self.watched = [], [], {}
        data = json.dumps(evt, ensure_ascii=False, separators=(",", ":")).encode()
        p = m.alloc(len(data))
        m.wr(p, data)
        self.aggregate(self.decode, self.event, p, len(data))
        row = self.layouts[tag]
        assert m.rq(self.event) == row["head"]
        body = next(iter(evt.values()))
        self.ids = (
            cid,
            body.get("connection_id", body.get("player_id", body.get("entity_id"))),
        )
        strings = []
        for key, offset in row["offsets"].items():
            val = body
            for k in key.split("."):
                val = val[k]
            if isinstance(val, str) and (val.startswith("样本") or tag in SPECIAL):
                field = self.text(self.event + offset)
                assert field[2] == val.encode()
                if self.watch("input" + str(offset), field):
                    strings.append(offset)
        self.before = self.pending()
        m.wr(self.q + 80, bytes([staged]))
        self.busy = busy
        if busy:
            m.wr(self.q + 16, pack("<Q", 1))
        self.active = True
        try:
            m.invoke(
                self.up, cid, self.event, self.stream, self.client, self.client + 64
            )
        except Stop as exc:
            assert busy and exc.args[0] == "src/graphwar_remote_event_handler.rs"
            if not self.path:
                expected = 156 if line else 158 if cid == 42 else 160
                assert exc.args[1:] == (expected, 25)
            self.stops.append(exc.args[1:])
            self.ops.append("panic")
            print("busy", *exc.args)
        else:
            assert not busy
        finally:
            self.active = False
        if busy:
            assert m.rq(self.ban) == 2 and m.rq(self.q + 16) == 1
            assert sorted(n for n, _ in self.watched.values()) == ["input32", "input8"]
            # Stop before unwinding. Restore the test headers, leave guest allocations alone.
            m.wr(self.q + 16, bytes(8))
            m.wr(self.ban, pack("<Q", 1))
        else:
            assert not self.watched, self.watched
            assert m.rq(self.ban) == 1
        assert m.rq(self.players) == 1 and self.owners() == {101: 10, 102: 20}
        after = list(self.before)
        if tag == 4 and not busy:
            after[staged] += 1
        assert self.pending() == tuple(after)
        params = (
            tag,
            staged,
            line is None,
            self.role == "previous",
            sorted(strings),
            busy,
            tag == 4 and cid == 42,
        )
        match(self.ops, *params)
        if line is not None:
            ((template, args),) = self.outputs
            self.outputs.clear()
            out = m.alloc(24)
            self.aggregate(self.format, out, template, args)
            got = self.text(out)[2]
            assert got == line, (tag, got, line)
            self.count["lines"] += 1
        else:
            assert not self.outputs
        self.count["events"] += 1
        if not busy:
            self.count["inputs"] += len(strings)
        self.count["formats"] += self.ops.count("format") + self.ops.count("prefix")
        return self.ops, params

    def run_checks(self, negative):
        self.utc = PREFIX.split(b"]")[0][1:]
        rejected = 0
        work = cases()
        known = {
            "NewConnectionRequest": {"major_version": "2.0", "minor_version": "60"}
        }
        compatible = [(4, cid, known, None, False) for cid in (41, 42)]
        self.stops = []
        busy = [next(row for row in work if row[0] == 4), *compatible]
        work.extend(compatible)
        work.extend((*r, True) for r in busy)
        for case in work:
            ops, params = self.step(*case)
            if case[0] in (35, 62, 4, 8, 9, 32, 59, 70):
                print(case[0], *self.sites)
            if negative:
                tag, staged, silent, previous, strings, busy, reason = params
                wrong = []
                if not silent:
                    wrong.append(
                        (
                            ops,
                            (tag, staged, silent, not previous, strings, busy, reason),
                        )
                    )
                for i in range(len(ops)):
                    wrong.append((ops[:i] + ops[i + 1 :], params))
                    if i and ops[i] != ops[i - 1]:
                        swapped = ops.copy()
                        swapped[i - 1], swapped[i] = swapped[i], swapped[i - 1]
                        wrong.append((swapped, params))
                for altered, criteria in wrong:
                    try:
                        match(altered, *criteria)
                    except AssertionError:
                        rejected += 1
                    else:
                        raise AssertionError((altered, criteria))
        assert len(set(self.stops)) == (1 if self.role == "previous" else 3)
        assert self.clocks == 66 and self.pending() == (7, 1)
        assert (
            self.count["events"] == 78
            and self.count["lines"] == 66
            and self.count["inputs"] == 38
        )
        assert self.count["formats"] == (125 if self.role == "previous" else 59)
        assert len(set(self.fmt.values())) == 2
        if negative:
            assert rejected == (1490 if self.role == "previous" else 1090)
        print(
            "verified",
            dict(self.count),
            "formatters",
            tuple(hex(self.fmt[i]) for i in (0, 1)),
            "rejected",
            rejected,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    for role in ("player", "previous"):
        parser.add_argument("--" + role, action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    images = player_elf_machines(args.player, args.previous)
    stamp = bytes.fromhex("1a40fd00 00000000 c0d45407")
    server = Server()
    state = next(row for stage, row in timeline(server) if stage == "populated")
    addresses = dict(state["ips"])
    assert addresses[41] not in state["bans"] and addresses[42] in state["bans"]
    for name in ("linux", "android", "windows"):
        Probe(server, name, stamp).run_checks(args.negative)
    for arch, data in slices().items():
        image = Mach(
            arch,
            data,
            extra_crates=[
                b"__rust_alloc",
                b"panic_already",
                b"__rust_dealloc",
                b"3Utc3now",
                b"5stdio6__print",
                b"5alloc3fmt6format12format_inner",
            ],
        )
        Probe(server, arch, stamp, image=image).run_checks(args.negative)
    for role in ("player", "previous"):
        for p in getattr(args, role):
            arch = "android" if images[p] == 183 else "linux"
            Probe(server, arch, stamp, role, p).run_checks(args.negative)


if __name__ == "__main__":
    main()
