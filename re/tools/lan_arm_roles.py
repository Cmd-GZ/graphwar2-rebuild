#!/usr/bin/env python3
"""Check the inline Android ARM64 LAN expiry and broadcast clock calls.

Use --previous for the borrowed Instant ABI, --player for the two by-value
subtractions. No guest code runs unless --cases is passed.
"""

import argparse
import re
from collections import defaultdict
from hashlib import file_digest, sha256
from pathlib import Path
from struct import pack, unpack_from
import subprocess
from types import SimpleNamespace

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from arm64_sym import Elf

REFERENCE = Path(".reference/steam/android-2.0.60/libgraphwarrust.so")
ORIGINAL = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
LAN = "graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6"
NOW = "<std::time::Instant>::now"
SUB = "<std::time::Instant as core::ops::arith::Sub>::sub"
ALIASES = {
    "<std::time::Instant>::" + s
    for s in ("duration_since", "saturating_duration_since")
}
TIMESPEC = "<std::sys::pal::unix::time::Timespec>::"
FREE = "__rustc::__rust_dealloc"
CS = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
CS.detail = True


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def dis(data, pc):
    code = list(CS.disasm(data, pc))
    check(len(code) * 4 == len(data), "incomplete ARM64 disassembly")
    return code


def op(i):
    return f"{i.mnemonic} {i.op_str}"


def target(i):
    return i.operands[-1].imm


class Image(Elf):
    def __init__(self, path, role):
        super().__init__(path)
        self.sha = sha256(self.data).hexdigest()
        self.role = role
        original = role == "reference"
        check(
            (self.sha == ORIGINAL) == original,
            "Android 2.0.60 fingerprint or reference as player",
        )
        check(
            ".note.android.ident" in self.secs
            and ".symtab" in self.secs
            and unpack_from("<H", self.data, 16)[0] == 3,
            "need unstripped Android shared library",
        )
        names = defaultdict(set)
        sizes = {}
        cmd = ["nm", "-nSC", "--defined-only", "--", path]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as nm:
            for line in nm.stdout:
                fields = line.split(None, 3)
                if len(fields) == 4 and fields[2] in ("t", "T"):
                    pc = int(fields[0], 16)
                    names[pc].add(fields[3].rstrip())
                    sizes[pc] = int(fields[1], 16)
            check(nm.wait() == 0, "nm failed")
        with path.open("rb") as src:
            check(
                file_digest(src, "sha256").hexdigest() == self.sha,
                "image changed during scan",
            )

        def find(*labels):
            hits = [p for p, ns in names.items() if ns.intersection(labels)]
            check(
                len(hits) == 1 and names[hits[0]] == set(labels),
                f"missing or ambiguous: {labels}",
            )
            return hits[0]

        root = "graphwarrust" if original else "gw2_rebuild"
        variants = {f"{root}::{LAN}::process", f"<{root}::{LAN}>::process"}
        entries = [n for ns in names.values() for n in ns if n in variants]
        check(len(entries) == 1, "need one named LAN process")
        self.entry = find(*entries)
        self.now, self.sub, self.since, self.free = (
            find(NOW),
            find(SUB),
            find(*ALIASES),
            find(FREE),
        )
        self.delta = self.since if role == "previous" else self.sub
        self.code = dis(self.read(self.entry, sizes[self.entry]), self.entry)
        self.retains = {
            pc
            for pc, ns in names.items()
            if any("hashbrown::map::HashMap" in n and "::retain" in n for n in ns)
        }
        self.inserts = {
            pc
            for pc, ns in names.items()
            if any(
                "hashbrown::map::HashMap" in n and n.endswith("::insert") for n in ns
            )
        }
        check(self.retains and self.inserts, "no named HashMap controls")
        check(
            not any(
                "LanGameInfoInt" in n or LAN in n
                for p in self.retains
                for n in names[p]
            ),
            "standalone named LAN retain: review new layout",
        )
        check(
            not any(
                any(n.startswith(label + "::") for label in variants)
                for ns in names.values()
                for n in ns
            ),
            "inspect extra process symbol",
        )
        check(
            not any(
                i.mnemonic in ("br", "blr")
                or i.mnemonic in ("b", "bl")
                and target(i) in self.retains
                for i in self.code
            ),
            "unresolved dispatch or standalone retain edge",
        )
        self.clock = find(TIMESPEC + "now")
        self.diff = find(TIMESPEC + "sub_timespec")
        self.clock_plt = self.clock_chain()
        if original:
            check(
                (
                    self.entry,
                    sizes[self.entry],
                    len(self.retains),
                    self.now,
                    self.sub,
                    self.since,
                    self.clock_plt,
                )
                == (0x3DE310, 0x7F8, 7, 0x80B0E0, 0x81F044, 0x80B094, 0x845310),
                "original pins",
            )

    def clock_chain(self):
        now = dis(self.read(self.now, 8), self.now)
        check(
            op(now[0]) == "mov w0, #1"
            and now[1].mnemonic == "b"
            and target(now[1]) == self.clock,
            "Instant clock ID",
        )
        code = dis(self.read(self.clock, 24), self.clock)
        check(op(code[-2]) == "mov x1, sp" and code[-1].mnemonic == "bl", "clock call")
        plt = target(code[-1])
        a, load, add, br = dis(self.read(plt, 16), plt)
        check(
            a.mnemonic == "adrp"
            and a.op_str.startswith("x16, ")
            and load.op_str.startswith("x17, [x16")
            and load.mnemonic == "ldr"
            and add.mnemonic == "add"
            and add.op_str.startswith("x16, x16, ")
            and target(add) == load.operands[1].mem.disp
            and op(br) == "br x17",
            "clock PLT",
        )
        slot = target(a) + target(add)
        rel = self.secs[".rela.plt"]
        hits = []
        for at in range(rel["off"], rel["off"] + rel["size"], 24):
            place, info, val = unpack_from("<QQq", self.data, at)
            if place == slot:
                sym = self.secs[".dynsym"]["off"] + (info >> 32) * 24
                string = (
                    self.secs[".dynstr"]["off"] + unpack_from("<I", self.data, sym)[0]
                )
                hits.append(
                    (
                        info & 0xFFFFFFFF,
                        val,
                        self.data[string : self.data.index(b"\0", string)],
                    )
                )
        check(hits == [(1026, 0, b"clock_gettime")], "clock JUMP_SLOT")
        delta = dis(
            self.read(self.delta, 0x4C if self.delta == self.since else 0x50),
            self.delta,
        )
        check(
            [target(i) for i in delta if i.mnemonic == "bl"] == [self.diff]
            and list(map(op, delta[-6:-3]))
            == ["cmp w8, #0", "csel w1, wzr, w10, ne", "csel x0, xzr, x9, ne"],
            "saturating time difference",
        )
        return plt


def loop_shape(loop, now, delta, release):
    """Preserve all instructions except checked call arguments and relative targets."""
    selected = loop[: now + 1] + loop[delta:]
    indices = {i.address: j for j, i in enumerate(selected)}
    indices[loop[-1].address + 4] = len(selected)
    names = {
        loop[j].address: s
        for j, s in ((now, "now"), (delta, "delta"), (release, "free"))
    }
    result = []
    for i in selected:
        if i.mnemonic == "bl":
            result.append(names[i.address])
        elif i.mnemonic in ("b", "cbz", "cbnz", "b.lo", "b.ls"):
            check(target(i) in indices, "room loop edge")
            result.append(op(i).split("#")[0] + str(indices[target(i)]))
        else:
            result.append(op(i))
    return result


def room_form(code):
    # Two observed allocations for the same 84-instruction scan. x20
    # holds the count after the first load, even when self arrives in x22.
    hits = [
        (k, r)
        for k, i in enumerate(code)
        for r in (20, 22)
        if op(i) == f"ldr x20, [x{r}, #0x90]"
    ]
    check(len(hits) == 1, "room count")
    start, receiver = hits[0]
    prefix = list(map(op, code[:start]))
    init, save = f"mov x{receiver}, x0", f"str x{receiver}, [sp, #0x18]"
    check(
        init in prefix and save in prefix and prefix.index(init) < prefix.index(save),
        "receiver spill",
    )
    return start, receiver


def canonical_loop(shape, receiver):
    if receiver == 20:
        return shape
    registers = {"x24": "x28", "x25": "x24", "x26": "x25", "x27": "x26", "x28": "x27"}
    return [
        "ldr x20, [x20, #0x90]",
        *(re.sub(r"\bx2[45678]\b", lambda m: registers[m[0]], s) for s in shape[1:]),
    ]


def inspect(img, code):
    old = img.role == "previous"
    start, receiver = room_form(code)
    remaining, mask, base, growth, broadcast = (
        ("x24", "x26", "x25", "x28", "x23")
        if receiver == 20
        else ("x25", "x27", "x26", "x24", "x24")
    )
    skip = code[start + 1]
    check(
        skip.mnemonic == "cbz" and skip.op_str.startswith("x20, "), "empty table guard"
    )
    end = (target(skip) - img.entry) // 4
    loop = code[start:end]
    check(
        0 < start < end < len(code)
        and op(loop[2]) == "ldr x9, [sp, #0x18]"
        and op(loop[4]) == "ldp x19, x8, [x9, #0x78]"
        and op(loop[5]) == f"ldr {growth}, [x9, #0x88]",
        "room map",
    )
    earlier = [
        i for i in code[:start] if i.mnemonic == "bl" and target(i) in img.inserts
    ]
    check(len(earlier) == 1, "insert before scan")
    calls = [j for j, i in enumerate(loop) if i.mnemonic == "bl"]
    check(
        [target(loop[j]) for j in calls] == [img.now, img.delta, img.free], "room calls"
    )
    now, delta, release = calls
    check(
        op(loop[now - 6]) == "mov w9, #0x78"
        and list(map(op, loop[now - 3 : now]))
        == [
            f"smaddl x23, w8, w9, {base}",
            "ldur x21, [x23, #-0x10]",
            "ldur w22, [x23, #-8]",
        ],
        "room timestamp",
    )
    args = ["mov x2, x21", "mov w3, w22"]
    frame = ["stur x0, [x29, #-0x68]", "stur w1, [x29, #-0x60]", "sub x0, x29, #0x68"]
    if old:
        args = frame + ["mov x1, x21", "mov w2, w22"]
    check(list(map(op, loop[now + 1 : delta])) == args, "room ABI")
    cmp, jump = loop[delta + 1 : delta + 3]
    check(
        op(cmp) == "cmp x0, #0xa"
        and jump.mnemonic == "b.lo"
        and target(jump) == loop[14].address
        and op(loop[15]) == f"sub {remaining}, {remaining}, #1"
        and op(loop[16]) == f"and {mask}, x8, {mask}",
        "room cutoff",
    )
    writes = list(map(op, loop[delta + 3 : release]))
    check(
        all(
            writes.count(s) == 2
            for s in (
                "strb w10, [x19, x8]",
                "strb w10, [x9, #8]",
                "str x20, [x11, #0x90]",
                "ldur x1, [x23, #-0x58]",
            )
        )
        and writes[-2:] == ["ldur x0, [x23, #-0x50]", "mov w2, #1"],
        "erase and cleanup",
    )
    shape = canonical_loop(loop_shape(loop, now, delta, release), receiver)
    section = code[end : end + 24]
    nxt = [j for j, i in enumerate(section) if i.mnemonic == "bl"]
    check(
        len(nxt) >= 3 and [target(section[j]) for j in nxt[:2]] == [img.now, img.delta],
        "broadcast calls",
    )
    wake, sub, due = nxt[:3]
    args = [f"ldr x2, [{broadcast}, #0x48]", f"ldr w3, [{broadcast}, #0x50]"]
    if old:
        args = (
            [f"ldr x8, [{broadcast}, #0x48]", f"ldr w2, [{broadcast}, #0x50]"]
            + frame
            + ["mov x1, x8"]
        )
    check(list(map(op, section[wake + 1 : sub])) == args, "broadcast ABI")
    guard = section[wake - 1]
    check(
        guard.mnemonic == "b.eq"
        and op(section[0]) == f"ldr {broadcast}, [sp, #0x18]"
        and op(section[wake - 3]) == f"ldr x8, [{broadcast}]"
        and op(section[wake - 2]) == "cmp x8, x9",
        "broadcast presence",
    )
    stop, enter = target(guard), section[due].address
    gate = list(map(op, section[sub + 1 : due]))
    check(
        gate
        in (
            [
                f"cbz x0, #{stop:#x}",
                "cmp x0, #1",
                f"b.ne #{enter:#x}",
                f"cbz w1, #{stop:#x}",
            ],
            [
                "cmp x0, #1",
                f"b.ne #{enter - 4:#x}",
                f"cbnz w1, #{enter:#x}",
                f"b #{stop:#x}",
                f"cbz x0, #{stop:#x}",
            ],
        ),
        "broadcast cutoff",
    )
    return SimpleNamespace(
        receiver=receiver,
        start=loop[0].address,
        end=target(skip),
        ticks=loop[now].address,
        delta=loop[delta].address,
        cutoff=cmp.address,
        release=loop[release].address,
        broadcast=section[wake].address,
        due_delta=section[sub].address,
        stop=stop,
        enter=enter,
        shape=shape,
    )


def negative(img, sites):
    """Change actual A64 instruction words in RAM, then redisassemble and recheck."""
    cases = [
        (sites.start, 0xF9404AD4, "receiver spill"),  # change x20 to x22
        (sites.ticks, 0xD503201F, "room calls"),
        (
            sites.delta,
            0x94000000 | ((img.since - sites.delta) // 4 & 0x3FFFFFF),
            "room calls",
        ),
        (sites.ticks - 4, 0xB85F02F6, "room timestamp"),  # load nanos from seconds
        (sites.cutoff, 0xF1002C1F, "room cutoff"),  # cmp x0, #11
        (sites.cutoff + 4, None, "room cutoff"),  # b.ls
        (sites.release - 4, 0xD503201F, "erase and cleanup"),
        (
            sites.due_delta,
            0x94000000 | ((img.since - sites.due_delta) // 4 & 0x3FFFFFF),
            "broadcast calls",
        ),
        (sites.enter - 4, 0xD503201F, "broadcast cutoff"),
    ]
    for pc, word, reason in cases:
        alt = list(img.code)
        j = (pc - img.entry) // 4
        if word is None:
            word = (int.from_bytes(alt[j].bytes, "little") & ~15) | 9
        (changed,) = dis(pack("<I", word), pc)
        check(op(changed) != op(alt[j]), "ineffective control")
        alt[j] = changed
        try:
            inspect(img, alt)
        except ValueError as exc:
            check(str(exc) == reason, (str(exc), reason))
        else:
            raise AssertionError(("accepted mutation", hex(pc), reason))
    print(f"Rejected {len(cases)} mutated instructions")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--cases",
        action="store_true",
        help="also run isolated guest time and expiry fragments",
    )
    for key in ("previous", "player"):
        p.add_argument("--" + key, type=Path, action="append", default=[])
    args = p.parse_args()
    seen = set()
    for role, files in (
        ("reference", [REFERENCE]),
        ("previous", args.previous),
        ("player", args.player),
    ):
        if not files:
            print(role, "NOT RUN")
        for path in files:
            img = Image(path, role)
            check(img.sha not in seen, "repeated library")
            seen.add(img.sha)
            s = inspect(img, img.code)
            if role == "reference":
                check(
                    (
                        s.start,
                        s.end,
                        s.ticks,
                        s.delta,
                        s.cutoff,
                        s.release,
                        s.broadcast,
                        s.due_delta,
                    )
                    == (
                        0x3DE654,
                        0x3DE7A4,
                        0x3DE6D4,
                        0x3DE6E0,
                        0x3DE6E4,
                        0x3DE79C,
                        0x3DE7B8,
                        0x3DE7C4,
                    ),
                    "reference sites",
                )
                reference = s.shape
                if args.negative:
                    negative(img, s)
            check(s.shape == reference, "review changed ARM expiry loop")
            print(role, path, img.sha)
            print(
                f"process {img.entry:#x} loop {s.start:#x}..{s.end:#x} clock {s.ticks:#x} "
                f"delta {s.delta:#x} cmp {s.cutoff:#x} free {s.release:#x} "
                f"broadcast {s.broadcast:#x}/{s.due_delta:#x} -> {img.delta:#x} "
                f"({('duration_since aliases' if role == 'previous' else 'Sub')}) "
                f"shape={len(s.shape)} clock_gettime@plt={img.clock_plt:#x}"
            )
            if args.cases:
                from lan_arm_boundaries import trial

                trace = trial(img, s)
                if role == "reference":
                    baseline = trace
                check(trace == baseline, "different guest expiry or broadcast boundary")
            del img
    if not args.cases:
        print("Guest boundary checks NOT RUN")


if __name__ == "__main__":
    main()
