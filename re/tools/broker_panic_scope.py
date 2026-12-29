#!/usr/bin/env python3
"""Read the 2.0.60 directory handler's panic and cleanup paths, without execution.

Addresses are RVAs in PE, unslid addresses per Mach-O slice and ELF virtual
addresses on Android. Counts concern static edges, not a process outcome.
"""

import argparse
from collections import defaultdict
from pathlib import Path
import re
from struct import iter_unpack, unpack
import subprocess

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from v3_gap_b6_backend_drop import (
    GenericElf64,
    MachO64,
    Pe64,
    ROOT,
    parse_lsda,
    _uleb,
    _sleb,
)
from win_names import PE

PATH = b"src/graphwar_server_broker_handler.rs"
# A process virtual on each platform, identified again by its context and calls.
TARGETS = (
    ("windows_x64", "windows/graphwarrust-2.0.60.dll", 0x1CAD60),
    ("android_arm64", "steam/android-2.0.60/libgraphwarrust.so", 0x3A0E18),
    ("macos_x64", "macos/libgraphwarrust-x86_64.dylib", 0x124390),
    ("macos_arm64", "macos/libgraphwarrust-arm64.dylib", 0x167EDC),
)


class Mismatch(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Mismatch(str(reason))


def one(rows, label):
    rows = list(rows)
    require(len(rows) == 1, (label, len(rows)))
    return rows[0]


class Image:
    def __init__(self, root, name, relative, entry):
        self.name, self.entry = name, entry
        self.arm = name.endswith("arm64")
        self.win = name.startswith("windows")
        self.android = name.startswith("android")
        self.dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if self.arm else Cs(CS_ARCH_X86, CS_MODE_64)
        self.call, self.tail = ("bl", "b") if self.arm else ("call", "jmp")
        path = root / relative
        self.symbols = defaultdict(list)
        # All three readers pin the entire file before decoding.
        if self.win:
            pe = Pe64(path, name)
            b = pe.image_base
            self.read = pe.read_rva
            self.end = {a - b: e - b for a, e, _ in pe.pdata.values()}
            for a, s in pe.syms:
                self.symbols[a - b].append(s)
            self.tables = {}
            for a, _, u in pe.pdata.values():
                h = self.read(u, 4)
                if h[0] == 0x19:
                    off = u + 4 + 4 * ((h[2] + 1) // 2)
                    handler = unpack("<I", self.read(off, 4))[0]
                    if self.named(handler, "rust_eh_personality"):
                        self.tables[a - b] = off + 4
            slots = PE(str(path))
            require(slots.data == pe.data, "PE image changed")
            self.ptr = {a - b: slots.u64(a) - b for t, a in slots.relocs() if t == 10}
        elif self.android:
            elf = GenericElf64(path, name)
            self.read = elf.read_va
            self.end = {a: e for a, e, _ in elf.fdes.values()}
            self.tables = {a: t for a, _, t in elf.fdes.values() if t}
            for a, _, s in elf.symtab_names():
                self.symbols[a].append(s)
            r = elf.secs[".rela.dyn"]
            self.ptr = {
                p: v for p, k, v in iter_unpack("<QQq", self.read(r["addr"], r["size"])) if k == 1027
            }
        else:
            mac = MachO64(path, name)
            self.read, self.end, self.tables = mac.read_va, mac.func_spans, mac.lsda_map
            for a, s in mac.syms:
                self.symbols[a].append(s)
            out = subprocess.check_output(
                ["llvm-objdump", "--macho", "--indirect-symbols", "--rebase", "-"], input=mac.data
            ).decode()
            for a, s in re.findall(r"^0x(\w+)\s+\d+ (__Unwind_\w+)$", out, re.M):
                self.symbols[int(a, 16)].append(s)
            rebases = re.findall(r"^__\S+\s+__\S+\s+(0x\w+)\s+pointer", out, re.M)
            self.ptr = {p: unpack("<Q", self.read(p, 8))[0] for p in (int(n, 16) for n in rebases)}
        self.cache = {}

    def named(self, pc, *parts):
        return any(all(p in s for p in parts) for s in self.symbols.get(pc, ()))

    def body(self, start):
        if start not in self.cache:
            length = self.end[start] - start
            rows = {p: (op, arg) for p, _, op, arg in self.dis.disasm_lite(self.read(start, length), start)}
            require(len(rows) > 0, ("decode", hex(start)))
            self.cache[start] = rows
        return self.cache[start]

    def edge(self, start, *parts, tail=False):
        op = self.tail if tail else self.call
        edges = []
        for p, (inst, args) in self.body(start).items():
            if inst == op and args.startswith(("#0x", "0x")):
                dst = number(args)
                if self.named(dst, *parts):
                    edges.append((p, dst))
        return one(edges, parts)

    def pad(self, start, site, action):
        table = self.tables[start]
        rows = parse_lsda(self.read(table, 4096), start, table)
        pad, act = one(((p, f) for a, b, p, f in rows if a <= site < b), "LSDA")
        require(pad in self.body(start) and act == action, ("landing pad", hex(site)))
        return pad

    def address(self, code, i, reg=None):
        part = list(code.items())[i : i + 2]
        rows = [r for _, r in part]
        op, a = rows[0]
        dst = a.split(",")[0]
        if self.arm:
            add, args = rows[1]
            d, s, k = args.split(", ")
            require(op == "adrp" and add == "add" and s == dst and reg in (d, None), "page")
            return number(a.split(", ")[1]) + number(k)
        require(op == "lea" and "[rip + " in a and reg in (dst, None), "RIP")
        return part[1][0] + int(a.split(" + ")[1][:-1], 0)


def number(s):
    return int(s.lstrip("#"), 0)


def route(im):
    # Follow the named wrapper and backend tail transfer in the linked image.
    entry = im.entry
    require(im.named(entry, "GraphwarRootNode", "ImplementsGodotVirtual", "virtual_fn"), "virtual")
    code = im.body(entry)
    pcs = [i for i, (op, a) in enumerate(code.values()) if op == "adrp" or (op == "lea" and "[rip +" in a)]
    labels = [im.read(im.address(code, i), n) for i, n in zip(pcs, (16, 7))]
    require(labels == [b"GraphwarRootNode", b"process"], "call context")
    wrap, handler = im.edge(entry, "handle_fallible_call")
    invoke, root = im.edge(handler, "GraphwarRootNode", "INode", "7process")
    tick, backend = im.edge(root, "GraphwarBackend7process")
    tail, broker = im.edge(backend, "GraphwarServerBrokerHandler7process", tail=True)
    poll, _ = im.edge(broker, "ServerBrokerRequestConnectionClient7process")
    panic_site, panic = im.edge(broker, "panicking5panic")
    require(poll < panic_site, "broker lookup")
    return wrap, handler, invoke, root, tick, backend, tail, broker, panic_site, panic


def dispatch(im, broker, site):
    code = im.body(broker)
    pcs, rows = list(code), list(code.values())
    tag = "x23" if im.android else ("x28" if im.arm else "r14")
    # Only the normalized enum discriminant is tested here. It is not a wire byte.
    require(("cmp", tag + ", " + ("#" if im.arm else "") + "0x40") in rows, "tag64")
    idx = rows.index(("cmp", tag + ", " + ("#" if im.arm else "") + "0x40"))
    first = rows.index(("cmp", tag + ", " + ("#" if im.arm else "") + "0x3e"))
    taken = "b.eq" if im.arm else "je"
    missed = "b.ne" if im.arm else "jne"
    require(first < idx and rows[idx - 1][0] == taken and rows[idx + 1][0] == missed, "tag arms")
    require(all(op in ("str", "stur") for op, _ in rows[first + 1 : idx - 1]), "comparison flags")
    dest = number(rows[idx + 1][1])
    require(number(rows[idx - 1][1]) in code and number(rows[idx - 1][1]) != dest, "first arm")
    j = pcs.index(dest)
    if im.arm:
        require(rows[j][0] == "str" and rows[j + 5] == ("mov", "w1, #0xe"), "AArch64 panic length")
        msg = im.address(code, j + 1, "x0")
        loc = im.address(code, j + 3, "x2")
        require(pcs[j + 6] == site, "AArch64 panic")
    else:
        require(
            rows[j][0] == "mov" and rows[j + 3] == ("mov", "edx, 0xe" if im.win else "esi, 0xe"),
            "x64 panic length",
        )
        msg = im.address(code, j + 1, "rcx" if im.win else "rdi")
        loc = im.address(code, j + 2, "r8" if im.win else "rdx")
        require(pcs[j + 4] == site, "x64 panic")
    require(im.read(msg, 14) == b"explicit panic", "panic payload")
    _, n, line, col = unpack("<QQII", im.read(loc, 24))
    require(
        n == len(PATH) and (line, col) == (129, 22) and loc in im.ptr and im.read(im.ptr[loc], n) == PATH,
        "Location",
    )
    return pcs[first], pcs[idx], msg, loc


def linear(im, start, pad, labels):
    # This only follows the cleanup for an unmatched event. Its tag is not 62.
    rows = im.body(start)
    pcs = list(rows)
    seen, steps = [], []
    idx = pcs.index(pad)
    for _ in range(24):
        p = pcs[idx]
        op, args = rows[p]
        steps.append((op, args))
        if op == im.tail:
            idx = pcs.index(number(args))
            continue
        if op == im.call:
            require(im.named(number(args), labels[len(seen)]), ("cleanup target", hex(p)))
            seen.append(p)
            if len(seen) == len(labels):
                return steps, seen
        else:
            require(
                op in {"mov", "lea", "add", "str", "ldr", "ldp", "inc", "cmp", "b.eq", "je"},
                ("cleanup instruction", hex(p)),
            )
        idx += 1
    raise Mismatch("truncated cleanup")


def runtime(im, panic):
    # Establish actual runtime edges. A hook can still intervene before the raise.
    _, fmt = im.edge(panic, "panicking9panic_fmt")
    _, begin = im.edge(fmt, "rust_begin_unwind")
    _, end = im.edge(begin, "rust_end_short_backtrace", "panic_handler")
    _, handler = im.edge(end, "panicking13panic_handler")
    hooks = [
        number(a)
        for op, a in im.body(handler).values()
        if op == im.call and a.startswith(("0x", "#0x")) and im.named(number(a), "panic_with_hook")
    ]
    require(len(hooks) == 2 and len(set(hooks)) == 1, "panic hooks")
    _, rust = im.edge(hooks[0], "10rust_panic")
    _, start = im.edge(rust, "___rust_start_panic")
    return im.edge(start, "_Unwind_RaiseException", tail=True)


def catch_record(im, handler, action):
    # action is a one-based byte offset, not an exception class or filter number.
    lsda = im.tables[handler]
    raw = im.read(lsda, 256)
    encoding = 0 if im.win else (0x9C if im.android else 0x9B)
    width = 8 if im.win or im.android else 4
    require(raw[:2] == bytes([255, encoding]), "LSDA format")
    n, k = _uleb(raw, 2)
    tt = k + n
    require(raw[k] == 1 and tt <= len(raw), "call table")
    n, k = _uleb(raw, k + 1)
    at = k + n + action - 1
    selector, j = _sleb(raw, at)
    offset, _ = _sleb(raw, j)
    second, j = _sleb(raw, j + offset)
    last, _ = _sleb(raw, j)
    require((selector, offset, second, last) == (1, -3, 0, 0), "filter and cleanup")
    require(raw[tt - width : tt] == bytes(width) and lsda + tt - width not in im.ptr, "first type slot")
    return lsda + at


def verify(im):
    wrap, handler, invoke, root, tick, backend, tail, broker, site, panic = route(im)
    first, second, msg, loc = dispatch(im, broker, site)
    raise_pc, raise_target = runtime(im, panic)
    bp = im.pad(broker, site, 0)
    cleanup, calls = linear(im, broker, bp, ("GraphwarEvent", "IntoIter", "TimeProbe", "_Unwind_Resume"))
    skip = "b.eq" if im.arm else "je"
    n = one((i for i, (op, a) in enumerate(cleanup) if op == skip), "skip")
    require(im.body(broker)[first] in cleanup[:n], "cleanup tag")
    require(sum(op in ("je", "b.eq") for op, _ in cleanup) == 1, "other cleanup branches")
    skip_to = number(cleanup[n][1])
    require(calls[0] < skip_to < calls[1] and skip_to in im.body(broker), "cleanup skip target")
    rp = im.pad(root, tick, 0)
    release, resume = linear(im, root, rp, ("_Unwind_Resume",))
    c = im.body(root)
    t = list(c).index(tick)
    ins = list(c.values())
    if im.arm:
        enter = [("mov", "x8, #-1"), ("str", "x8, [x20, #0x10]"), ("add", "x0, x20, #0x18")]
        leave = [("ldr", "x8, [x20, #0x10]"), ("add", "x8, x8, #1"), ("str", "x8, [x20, #0x10]")]
        require(release[:-1] == leave, "cleanup borrow")
    else:
        r, a = ("rdi", "rcx") if im.win else ("rbx", "rdi")
        enter = [("mov", f"qword ptr [{r} + 0x10], 0xffffffffffffffff"), ("lea", f"{a}, [{r} + 0x18]")]
        leave = [("inc", f"qword ptr [{r} + 0x10]")]
        require(release.count(leave[0]) == 1, "cleanup borrow")
    require(ins[t - len(enter) : t] == enter and ins[t + 1 : t + 1 + len(leave)] == leave, "normal borrow")
    hp = im.pad(handler, invoke, 5)
    filter_slot = catch_record(im, handler, 5)
    catch, edges = linear(im, handler, hp, ("MutGuard", "catch_unwind7cleanup", "failed_by_user_panic"))
    require(not any(op in ("je", "b.eq") for op, _ in catch), "catch fallthrough")
    vp = im.pad(im.entry, wrap, 0)
    _, outer = linear(im, im.entry, vp, ("CallContext", "panic_cannot_unwind"))
    return {
        "entry": im.entry,
        "wrap": wrap,
        "handler": handler,
        "invoke": invoke,
        "root": root,
        "tick": tick,
        "backend": backend,
        "tail": tail,
        "broker": broker,
        "tag62": first,
        "tag64": second,
        "msg": msg,
        "loc": loc,
        "site": site,
        "panic": panic,
        "raise_site": raise_pc,
        "raise": raise_target,
        "cleanup": bp,
        "event": calls[0],
        "iter": calls[1],
        "time": calls[2],
        "resume": calls[3],
        "release": rp,
        "root_resume": resume[0],
        "catch": hp,
        "filter": filter_slot,
        "guard": edges[0],
        "convert": edges[1],
        "report": edges[2],
        "outer": vp,
        "cannot_unwind": outer[1],
    }


def controls(im, row):
    # Mutate decoded views, not the file. Every case must reach a checked mismatch.
    n = 0

    def reject():
        nonlocal n
        try:
            verify(im)
        except Mismatch:
            n += 1
            return
        raise RuntimeError("accepted control")

    for owner, key in (
        ("broker", "tag64"),
        ("broker", "site"),
        ("broker", "event"),
        ("broker", "iter"),
        ("broker", "time"),
        ("broker", "resume"),
        ("backend", "tail"),
        ("root", "root_resume"),
        ("handler", "guard"),
        ("handler", "convert"),
        ("handler", "report"),
        ("entry", "cannot_unwind"),
    ):
        body = im.body(row[owner])
        p = row[key]
        op, a = body[p]
        body[p] = (op, "0x1" if key != "tag64" else a.replace("0x40", "0x3f"))
        try:
            reject()
        finally:
            body[p] = (op, a)
    old = im.read
    for key, delta in (("msg", 0), ("loc", 16), ("loc", 20), ("filter", 0)):
        addr = row[key] + delta

        def changed(p, n):
            data = old(p, n)
            if p <= addr < p + n:
                i = addr - p
                return data[:i] + bytes([data[i] ^ 1]) + data[i + 1 :]
            return data

        im.read = changed
        try:
            reject()
        finally:
            im.read = old
    body = im.body(row["broker"])
    j = list(body).index(row["tag64"])
    k = list(body)[j + 1]
    op, a = body[k]
    body[k] = ("b.eq" if im.arm else "je", a)
    try:
        reject()
    finally:
        body[k] = (op, a)
    require(verify(im) == row, "image not restored")
    return n


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=ROOT / ".reference")
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    count = 0
    for spec in TARGETS:
        im = Image(args.reference, *spec)
        row = verify(im)
        count += controls(im, row)
        print(im.name, " ".join(f"{k}={v:#x}" for k, v in row.items()))
    print(f"PASS four static paths, {count} controls. No process exit was measured.")


if __name__ == "__main__":
    main()
