"""Trace room command ownership through the Windows guest's local control channel.

Use the real constructor, channel factory, commands, queue, drain and receiver drop.
Substitute heap and memory operations, and capture the thread argument without
starting the worker. No network or operating system services are used.
"""

from argparse import ArgumentParser
import gc
from pathlib import Path
from struct import pack, unpack
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import x86_const as X

from itch_reference import require
from team_balance_layout import normalize
from windows_room import LEGACY, RoomImage, releases_pe


TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_commands.tsv"
METHODS = ("set_name", "setup_level", "reset_modes")
MODES = (
    "candidate",
    "baseline",
    "add",
    "push",
    "cached",
    "interpolated",
    "reserved",
    "indent",
)
SEND = "mpmc15Sender$LT$T$GT$4send17h"
RECV = "mpmc17Receiver$LT$T$GT$8try_recv17h"
INNER = "mpmc4list16Channel$LT$T$GT$8try_recv17h"
DROP = "mpmc..Receiver$LT$T$GT$$u20$as$u20$core..ops..drop..Drop$GT$4drop17h"
INPUTS = (
    (b"abc", b"")
    + tuple(b"x" * i for i in (1, 2, 3, 4, 5, 6, 10, 11, 12, 15, 16, 31, 59))
    + ("房间名".encode(), b"a\0b", b"", b"name_u")
)
STAGES = ("absent", "open", "closed")
EMPTY = 1 << 63
PREFIX = b"name_"


def name_layout(n, mode):
    length = 5 + n
    start = {"baseline": 8, "interpolated": 10, "reserved": length}.get(mode, 5)
    return start, start if length <= start else max(2 * start, length)


def q(*args):
    return pack("<" + "Q" * len(args), *args)


class Commands(RoomImage):
    def __init__(self, tag, path, digest=None):
        super().__init__(tag, path, digest)
        self.current = tag not in LEGACY
        self.mode = "original" if self.original else tag
        self.tracing = False
        self.pc = {
            m: self.proc(m) for m in (*METHODS, "start", "new", "game_server_thread")
        }
        self.obj, self.rx, self.src, self.buf = map(self.alloc, (160, 16, 128, 64))
        self.pending = []
        self.calls = 0
        self.blocks = []
        self.accepted = []
        self.copy = {
            self.B + p for _, k, p in self.pe.imports() if k in ("memcpy", "memmove")
        }
        for kind in ("alloc", "alloc_zeroed", "realloc", "dealloc"):
            self.observe(self.allocator_site(kind), self.heap, kind)
        self.live = self.memory_imports()
        self.invoke(self.pc["new"], self.obj, 0, 8341, 0)
        require(self.rq(self.obj) & 0xFFFFFFFF == 3, tag)
        self.name = b""
        self.ptr = 1
        self.capacity = 0
        self.cache()
        for kind, start, n, hook in [
            (UC_HOOK_MEM_READ, self.obj, 4, self.inspect_sender),
            (UC_HOOK_MEM_WRITE, self.obj + 48, 24, self.store),
        ]:
            self.uc.hook_add(kind, hook, begin=start, end=start + n - 1)
        start = self.pc["start"]
        self.hook(
            self.target(start, "spawn_unchecked17h" if self.current else "5spawn17h"),
            self.capture,
        )
        worker = self.pc["game_server_thread"]
        self.wrapper = bool(list(self.sites(worker, RECV)))
        self.recv = self.target(worker, RECV if self.wrapper else INNER)
        drops = list(self.sites(start, DROP))
        self.drop = drops[-1][1]
        require(
            drops[-2][1] == self.drop
            and all(d == self.drop for _, d in self.sites(worker, DROP)),
            tag,
        )
        self.send_targets = {}
        for name in METHODS:
            ((pc, dest),) = self.sites(self.pc[name], SEND)
            self.send_targets[name] = dest
            self.observe(pc, self.send, name)
            self.observe(pc + 5, self.returned, name)
        fmt = list(self.sites(self.pc["set_name"], "format_inner"))
        require(len(fmt) == int(self.mode in ("baseline", "interpolated")), (tag, fmt))

    def observe(self, pc, hook, label=None):
        self.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc, user_data=label)

    def hook(self, pc, callback):
        if any(self.rq(slot) == pc for slot in self.copy):
            self.observe(pc, self.memcpy)
        super().hook(pc, callback)

    def regs(self):
        return tuple(self.uc.reg_read(r) for r in self.ARGS)

    def capture(self, result, arg, *_):
        if self.current:
            arg = self.rq(self.uc.reg_read(X.UC_X86_REG_RSP) + 56) + 16
        require(self.rd(arg, 32) == self.rd(self.obj, 32), self.tag)
        self.wr(self.rx, self.rd(arg, 16))
        self.wr(result, q(111, 222, 333))
        return result

    def begin(self):
        self.invoke(self.pc["start"], self.obj)
        require(
            self.rd(self.obj, 16) == self.rd(self.rx, 16)
            and self.rq(self.rx) & 0xFFFFFFFF == 1,
            self.tag,
        )
        self.queue = self.rq(self.rx + 8)
        require(
            self.live[self.queue] == (512, 128)
            and self.rd(self.queue + 384, 17) == q(1, 1) + b"\0",
            self.tag,
        )
        self.cache()

    def drain(self):
        receiver = self.rx if self.wrapper else self.queue
        for message, data in self.pending:
            self.invoke(self.recv, self.buf, receiver)
            require(self.rd(self.buf, 24) == message, self.tag)
            cap, p, n = unpack("<3Q", message)
            if cap:
                require(self.rd(p, n) == data and self.live[p] == (cap, 1), self.tag)
                self.invoke(self.allocator_site("dealloc"), p, cap, 1)
            else:
                require(not data and (n, p) == (0, 1), self.tag)
        self.invoke(self.recv, self.buf, receiver)
        require(self.rq(self.buf) == EMPTY, "drain")
        self.invoke(self.drop, self.rx)
        require(self.rd(self.queue + 384, 17) == q(1, 0) + b"\1", self.tag)

    def cache(self):
        if self.current:
            require(
                self.rd(self.obj + 48, 24)
                == q(self.capacity, self.ptr, len(self.name)),
                self.tag,
            )
            if self.capacity:
                require(
                    self.live[self.ptr] == (self.capacity, 1)
                    and self.rd(self.ptr, len(self.name)) == self.name,
                    self.tag,
                )
            else:
                require(not self.name and self.ptr == 1, self.tag)

    def inspect_sender(self, uc, access, p, n, *_):
        if self.tracing and not self.checked:
            start = self.pc[self.method]
            require(
                p == self.obj
                and n == 4
                and start <= uc.reg_read(X.UC_X86_REG_RIP) < self.ends[start],
                self.tag,
            )
            self.cache()
            self.checked = True
            self.events.append("sender")

    def store(self, uc, _, p, n, v, *args):
        if self.tracing:
            require(
                self.current
                and self.method == "set_name"
                and not self.checked
                and n == 8,
                self.tag,
            )
            key, want = {
                48: ("cap", self.capacity),
                56: ("ptr", self.ptr),
                64: ("len", len(self.name)),
            }[p - self.obj]
            require(v == want, key)
            self.events.append(key)

    def alloc(self, size, align=16):
        p = super().alloc(size, align)
        if getattr(self, "tracing", False) and not self.sent:
            if not self.checked:
                require(self.current and self.method == "set_name", "store")
                self.ptr = p
            else:
                self.msg_ptr = p
        return p

    def heap(self, uc, pc, size, kind):
        if not self.tracing:
            return
        a, b, c, d = self.regs()
        if kind == "dealloc":
            require(self.live[a] == (b, c) == (b, 1), "allocation")
            if self.checked:
                require(
                    self.after and self.stage == "closed" and a == self.msg_ptr,
                    "release message",
                )
                self.events.append(("release", b))
            else:
                require(
                    a == self.old and self.rd(a, len(self.old_name)) == self.old_name,
                    "old cache",
                )
                self.events.append(("old", b))
        elif kind == "realloc":
            require(
                self.checked
                and not self.sent
                and a == self.msg_ptr
                and self.live[a] == (b, 1)
                and c == 1,
                "resize",
            )
            require(self.method == "set_name" and self.rd(a, 5) == PREFIX, "prefix")
            self.events.append(("grow", b, d))
        elif self.sent:
            require(
                not self.after and self.stage == "open" and (a, b) == (1000, 8),
                "queue block",
            )
            self.blocks.append(len(self.pending) + 1)
        else:
            require(kind == "alloc" and b == 1, kind)
            self.events.append(("message" if self.checked else "cache", a))

    def memcpy(self, *_):
        if not self.tracing or self.sent:
            return
        dst, src, n, _ = self.regs()
        if not n:
            self.events.append("copy0")
            return
        if not self.checked:
            require(
                self.method == "set_name" and dst == self.ptr and src == self.src,
                "cache copy",
            )
            self.events.append("store")
        else:
            is_name = self.method == "set_name"
            if is_name and dst == self.msg_ptr:
                require(
                    n == 5
                    and self.rd(src, 5) == PREFIX
                    and self.mode in ("baseline", "interpolated"),
                    "literal",
                )
                return
            require(dst == self.msg_ptr + (5 if is_name else 0), "append")
            cached = is_name and self.mode == "cached"
            require(
                src == (self.ptr if cached else self.src),
                ("source", self.tag, hex(src)),
            )
            self.events.append("cached" if cached else "input")
        require(n == len(self.data), "copy size")

    def send(self, uc, pc, size, method):
        require(
            self.tracing
            and self.method == method
            and self.checked
            and not self.sent
            and self.stage != "absent",
            method,
        )
        self.output, tx, msg, _ = self.regs()
        self.sent = True
        self.triplet = self.rd(msg, 24)
        cap, p, n = unpack("<3Q", self.triplet)
        require(
            tx == self.obj and n == len(self.command) and p == self.msg_ptr, "sender"
        )
        if n:
            require(
                self.live[p] == (cap, 1)
                and p not in (self.ptr, self.src)
                and self.rd(p, n) == self.command,
                "owned bytes",
            )
        else:
            require((cap, p) == (0, 1), "empty")
        if self.stage == "open" and method == "set_name":
            self.accepted.append((len(self.data), cap))
        self.events.append(("send", cap, n))

    def returned(self, uc, pc, size, method):
        require(
            self.tracing and self.sent and not self.after and self.method == method,
            method,
        )
        self.after = True
        if self.stage == "closed":
            require(self.rd(self.output, 24) == self.triplet, "returned payload")
            self.events.append("err")
        else:
            require(self.rq(self.output) == EMPTY and self.stage == "open", "accepted")
            self.events.append("ok")

    def issue(self, method, data):
        self.method, self.data = method, data
        self.events = []
        self.old, self.old_name = self.ptr, self.name
        before = dict(self.live)
        handle = self.rd(self.obj, 160)
        want = []
        size = len(data)
        if method == "set_name":
            self.command = PREFIX + data
            if self.current:
                if size:
                    want.extend([("cache", size), "store"])
                if self.capacity:
                    want.append(("old", self.capacity))
                    del before[self.ptr]
                want.extend(["cap", "ptr", "len"])
                self.ptr, self.name, self.capacity = 1, data, size
        elif method == "setup_level":
            self.command = data
        else:
            self.command = b"reset_modes"
        want.append("sender")
        length = len(self.command)
        start, cap = (
            name_layout(size, self.mode) if method == "set_name" else (length, length)
        )
        if self.stage != "absent":
            if start:
                want.append(("message", start))
            if cap != start:
                want.append(("grow", start, cap))
            if size:
                want.append(
                    "cached"
                    if method == "set_name" and self.mode == "cached"
                    else "input"
                )
            elif not self.current and method != "reset_modes":
                want.append("copy0")
            want.append(("send", cap, length))
            if self.stage == "open":
                want.append("ok")
            else:
                want.append("err")
                if cap:
                    want.append(("release", cap))
        self.msg_ptr = 1
        self.checked = self.sent = self.after = False
        self.wr(self.src, data + bytes([242]) * 8)
        self.tracing = True
        self.invoke(self.pc[method], self.obj, self.src, size)
        self.tracing = False
        require(
            self.events == want, (self.tag, self.stage, method, size, self.events, want)
        )
        require(self.rd(self.src, size + 8) == data + bytes([242]) * 8, "source")
        self.wr(self.src, b"\xdc" * 128)
        self.cache()
        if method == "set_name" and self.current:
            require(
                self.rd(self.obj, 48) == handle[:48]
                and self.rd(self.obj + 72, 88) == handle[72:],
                "handle",
            )
            if self.ptr != 1:
                before[self.ptr] = (size, 1)
        else:
            require(self.rd(self.obj, 160) == handle, "handle")
        if self.stage == "open":
            self.pending.append((self.triplet, self.command))
            if cap:
                before[self.msg_ptr] = cap, 1
            if len(self.pending) in (1, 31):
                ((block, layout),) = self.live.items() - before.items()
                require(layout == (1000, 8), "queue layout")
                before[block] = layout
        require(before == self.live, ("ownership", self.tag, self.stage, method, size))
        self.calls += 1

    def run(self):
        for stage in STAGES:
            self.stage = stage
            if stage == "open":
                self.begin()
            if stage == "closed":
                self.drain()
            for data in INPUTS:
                self.issue("set_name", data)
            self.issue("reset_modes", b"")
            for data in INPUTS:
                self.issue("setup_level", data)
        require(
            len(self.pending) == 2 * len(INPUTS) + 1 and self.blocks == [1, 31],
            "sequence",
        )
        if self.current:
            # A synthetic preexisting string with spare capacity and unchanged text.
            self.invoke(self.allocator_site("dealloc"), self.ptr, self.capacity, 1)
            self.ptr, _ = self.invoke(self.allocator_site("alloc"), 47, 1)
            self.capacity = 47
            self.wr(self.ptr, self.name)
            self.wr(self.obj + 48, q(47, self.ptr, len(self.name)))
            self.issue("set_name", self.name)
        require(len(set(self.send_targets.values())) == 1, "shared send")
        return dict(
            build=self.tag,
            **{k: hex(self.pc[k] - self.B) for k in METHODS},
            send=hex(self.send_targets["set_name"] - self.B),
            receive=hex(self.recv - self.B),
            receiver_drop=hex(self.drop - self.B),
            cache="+48" if self.current else "none",
            calls=self.calls,
            messages=len(self.pending),
            length_caps=",".join(f"{n}/{c}" for n, c in self.accepted),
        )


# Relative fields must resolve to the same roles even when code bytes match.
DISPLACEMENTS = {
    "set_name": "fail shim alloc copy free shim alloc send free grow copy fail free unwind",
    "setup_level": "fail shim alloc copy send free",
    "reset_modes": "shim alloc send free fail",
}
SIZES = {"long": (443, 190, 154), "short": (438, 177, 149)}
FAMILIES = {
    "w45": "early",
    "w47": "early",
    "w48": "early",
    "w50": "transition",
    "w53a": "long",
    "w53b": "short",
    "w54": "short",
    "w56": "long",
    "w57": "long",
    "w60": "long",
}


def project(vm):
    ctx = SimpleNamespace(vm=vm.uc, arm=False, tag=vm.tag)
    key = []
    for method in METHODS:
        pc = vm.pc[method]
        raw, offsets = normalize(ctx, pc, vm.ends[pc] - pc)
        key.append((raw, offsets))
    return key


def bindings(vm, method, fields):
    roles = {
        "alloc": vm.allocator_site("alloc"),
        "free": vm.allocator_site("dealloc"),
        "send": vm.send_targets[method],
        "fail": vm.sym(lambda s: s.endswith("7raw_vec12handle_error")),
        "shim": vm.sym(lambda s: s.endswith("___rust_no_alloc_shim_is_unstable_v2")),
    }
    if method != "reset_modes":
        roles["copy"] = vm.sym(lambda s: s == "memcpy")
    if method == "set_name":
        roles["grow"] = vm.target(vm.pc[method], "7reserve21do_reserve_and_handle")
        roles["unwind"] = vm.sym(lambda s: s == "_Unwind_Resume")
    for k, role in zip(fields, DISPLACEMENTS[method].split(), strict=True):
        pc = vm.pc[method] + k
        actual = pc + 4 + unpack("<i", vm.rd(pc, 4))[0]
        require(actual == roles[role], (vm.tag, method, k, role))


def reference(vm, refs, code):
    family = FAMILIES[vm.tag]
    require(refs.setdefault(family, code) == code, (vm.tag, "version"))
    if family in SIZES:
        for method, (raw, offsets), n in zip(METHODS, code, SIZES[family], strict=True):
            require(len(raw) == n, (vm.tag, method, len(raw)))
            bindings(vm, method, offsets)


def compare(vm, refs):
    code = project(vm)
    matches = []
    for method, item in zip(METHODS, code, strict=True):
        seen = [k for k, rows in refs.items() if rows[METHODS.index(method)] == item]
        require(len(seen) <= 1, "distinct references")
        ref = seen[0] if seen else None
        if ref:
            require(ref in SIZES, (vm.tag, method, ref))
            bindings(vm, method, item[1])
        matches.append(ref)
    want = vm.mode in ("candidate", "push", "indent", "add")
    require((matches[0] is not None) == want, (vm.tag, matches))
    require(matches[1] and matches[1] == matches[2], (vm.tag, matches))
    if want:
        require(matches[0] == matches[1], (vm.tag, matches))
    print(vm.tag, [len(a) for a, b in code], matches)
    return matches


def validate(rows):
    require(
        len(rows) == 10 and {r["build"] for r in rows} == FAMILIES.keys(),
        "Windows releases",
    )
    for row in rows:
        tag = row["build"]
        current = tag not in LEGACY
        require(row["cache"] == ("+48" if current else "none"), "room-name cache")
        require(
            int(row["calls"]) == 117 + current and int(row["messages"]) == 39,
            "coverage",
        )
        require(row["family"] == FAMILIES[tag], "family")
        pcs = [int(row[k], 16) for k in (*METHODS, "send", "receive", "receiver_drop")]
        require(min(pcs) > 0 and len(set(pcs)) == 6, "entry points")
        caps = [
            tuple(map(int, pair.split("/"))) for pair in row["length_caps"].split(",")
        ]
        require(
            caps == [(len(s), name_layout(len(s), "original")[1]) for s in INPUTS],
            "byte lengths",
        )


def histories():
    rows, refs = [], {}
    for spec in releases_pe():
        vm = Commands(*spec)
        row = vm.run()
        code = project(vm)
        reference(vm, refs, code)
        row["family"] = FAMILIES[vm.tag]
        rows.append(row)
        print(vm.tag, row["calls"], row["messages"], row["family"])
        del vm
        gc.collect()
    validate(rows)
    require(len(refs) == 4, "expected all four families")
    text = "\t".join(rows[0]) + "\n"
    text += "".join("\t".join(map(str, r.values())) + "\n" for r in rows)
    return text, refs


def main():
    ap = ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--dump", type=Path)
    players = ap.add_mutually_exclusive_group()
    players.add_argument("--players", type=Path, help="output of room_command_build.sh")
    players.add_argument("--player", type=Path, help="candidate DLL only")
    args = ap.parse_args()
    require(__debug__, "use python without -O")
    text, refs = histories()
    if args.check:
        require(text == TABLE.read_text(), "archived commands")
    else:
        with args.dump.open("x") as dest:
            dest.write(text)
    cases = []
    if args.players:
        cases = [(k, args.players / (k + ".dll")) for k in MODES]
    if args.player:
        cases = [("candidate", args.player)]
    for k, path in cases:
        vm = Commands(k, path)
        vm.run()
        compare(vm, refs)
        del vm
        gc.collect()


if __name__ == "__main__":
    main()
