#!/usr/bin/env python3
"""Check the Linux cleanup boundaries for client obstacle messages 39 through 42 and the first image.

Decode cleanup sites, assuming secondary drops return normally. Check direct
count-test edges without running the game, unwinder or engine.
"""

import argparse
from pathlib import Path
import subprocess

from addr_probe import Ctx, dis_list
from bot_launch_cleanup import unwind
from f2_fmt import shape
from linux_history_names import LINUX, check, pinned
from player_machine import player_elf_machines, rustc_196
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda, resolve_x64_call

METHODS = [
    "clear_obstacles",
    "add_obstacle",
    "destroy_obstacle",
    "queue_destroy_obstacle",
]
REFERENCE = [0x3F19A0, 0x3F17A0, 0x3F1B30, 0x3F20F0]
TARGETS = {
    "publish": (0x3D3530, "::GraphwarEventQueue>::add_event"),
    "borrow": (0x9252F0, "core::cell::panic_already_borrowed"),
    "draw": (0x3F11E0, "::GraphwarObstacleData>::draw_circle"),
    "remote": (0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event"),
    "slow": (0x525830, "::GraphwarObstacleManager>>>::drop_slow"),
    "wake": (0x8F5DB0, "::sync::mutex::futex::Mutex>::wake"),
    "count": (0x907300, "std::panicking::panic_count::is_zero_slow_path"),
}


def end(i):
    return i.address + i.size


class Image(Ctx):
    def __init__(self, path):
        super().__init__(path or LINUX)
        self.rd = self.read
        sec = self.elf.sec(".eh_frame")
        self.eh = parse_elf_eh_frame(self.elf.data, sec["offset"], sec["size"], sec["addr"])
        self.resume = unwind(self.elf, path)
        if path:
            pairs = [
                line.split(None, 2)
                for line in subprocess.check_output(["nm", "-C", path], text=True).splitlines()
            ]

            def one(s):
                [pc] = {
                    int(r[0], 16)
                    for r in pairs
                    if len(r) == 3 and r[1].lower() == "t" and r[2].endswith(s)
                }
                return pc

            self.methods = [one("::GraphwarObstacleManager>::" + m) for m in METHODS]
            self.t = {k: one(s) for k, (_, s) in TARGETS.items()}
            self.copy = one("::GraphwarObstacleManager>::get_image")
            self.capacity = one("alloc::raw_vec::handle_error")
            self.texture = one(
                "::ObstacleDrawer>::update"
                if rustc_196(path)
                else "::GraphwarPlane as godot_core::gen::classes::control::re_export::IControl>::process"
            )
        else:
            check(self.rel[0x9BAC98] == 0x3C2530, "RELATIVE anchor")
            self.methods = REFERENCE
            self.t = {k: p for k, (p, _) in TARGETS.items()}
            self.copy = self.texture = 0x3EE190
            self.capacity = 0x91DD8C
        self.memcpy = {
            int(i[0], 16)
            for i in map(
                str.split,
                subprocess.check_output(["readelf", "-rW", path or LINUX], text=True).splitlines(),
            )
            if len(i) >= 5 and i[2] == "R_X86_64_GLOB_DAT" and i[4].split("@")[0] == "memcpy"
        }
        check(self.memcpy, "memcpy relocation")

    def dest(self, i):
        return (resolve_x64_call(i, self.rel) or (None,))[0]

    def guard(self, pc):
        a, b = self.fde_extent(pc)
        check(a == pc and (b - a) == 65, "guard extent")
        edges = [
            self.dest(i)
            for i in dis_list(self, a, b)
            if i.mnemonic in ("call", "jmp") and self.owner(self.dest(i)) != pc
        ]
        check(edges == [self.t["wake"], self.t["count"]], "guard helper targets")
        return shape(self, a, b - a)


class Body:
    def __init__(self, m, p):
        self.m = m
        lo, hi, ls = m.eh[p]
        check(ls and (lo, hi) == m.fde_extent(p), "FDE or LSDA")
        self.regions = parse_lsda(m.read(ls, 16384), lo, ls)
        self.code = {i.address: i for i in dis_list(m, lo, hi)}
        check(end(list(self.code.values())[-1]) == hi, "FDE decode")

    def site(self, pc):
        [i] = [i for i in self.code.values() if i.mnemonic == "call" and self.m.dest(i) == pc]
        [(a, b, pad, kind)] = [row for row in self.regions if row[0] <= i.address < row[1]]
        check(
            a <= i.address < end(i) <= b and kind == 0 and (not pad or pad in self.code),
            "LSDA call site",
        )
        return i, pad

    def destroy_key(self, slot):
        # Both codegen layouts save the selected index before fetching coordinates.
        head = list(self.code.values())[:26]
        [index] = [x for x in head if x.mnemonic == "lea" and x.op_str.endswith(" - 2]")]
        reg = index.op_str.split(",")[0]
        [jump] = [x for x in head if x.mnemonic == "lea" and "[rip" in x.op_str]
        k = head.index(jump)
        check(
            head[k + 1].mnemonic == "movsxd"
            and head[k + 1].op_str.endswith("+ " + reg + "*4]")
            and head[k + 3].mnemonic == "jmp",
            "entry switch",
        )
        base = end(jump) + jump.disp
        entry = base + int.from_bytes(self.m.read(base + 4 * (41 - 2), 4), "little", signed=True)
        save = self.code[entry]
        tests = head[:k] + [save]
        check(
            any(i.mnemonic == "mov" and i.op_str == slot + ", " + reg for i in tests),
            "saved switch index",
        )
        first = save if save.mnemonic == "movups" else self.code[end(save)]
        check(
            first.mnemonic == "movups" and first.op_str == "xmm0, xmmword ptr [rbx + 8]",
            "destroy inputs",
        )

    def actions(self, pad, field, guard):
        if not pad:
            return ()
        out = []
        for _ in range(12):
            i = self.code[pad]
            pad = end(i)
            if i.mnemonic == "inc":
                check(i.op_str == field, "wrong queue")
                out.append("queue")
            elif i.mnemonic == "call":
                target = self.m.dest(i)
                if target == self.m.resume:
                    return tuple(out)
                check(self.m.guard(target) == guard, "mutex guard")
                out.append("unlock")
            elif i.mnemonic == "jmp":
                pad = self.m.dest(i)
            else:
                check(
                    (i.mnemonic, i.op_str)
                    in {
                        ("mov", "r14, rax"),
                        ("movzx", "esi, bpl"),
                        ("mov", "rdi, rbx"),
                        ("mov", "rdi, r14"),
                        ("mov", "rdi, rax"),
                    },
                    "cleanup transfer",
                )
        raise ValueError("no resume")

    def queue(self, tag, guard, change):
        send, sp = self.site(self.m.t["publish"])
        fail, bp = self.site(self.m.t["borrow"])
        release = self.code[end(send)]
        field = release.op_str
        check(release.mnemonic == "inc" and field.endswith(" + 0x10]"), "success release")
        instructions = list(self.code.values())
        before = instructions[: instructions.index(send)]
        [take] = [
            i for i in before if i.mnemonic == "mov" and i.op_str == field + ", 0xffffffffffffffff"
        ]
        check(take.address < send.address and sp, "exclusive queue")
        if tag == 39 and change == "swap":
            sp, bp = bp, sp
        if tag == 39 and change == "omit":
            bp = 0
        lock = ("unlock",) if tag == 39 else ()
        check(self.actions(sp, field, guard) == ("queue",) + lock, "publish cleanup")
        check(self.actions(bp, field, guard) == lock, "borrow cleanup")
        if tag in (40, 41):
            draw, dp = self.site(self.m.t["draw"])
            [unlock] = [
                i for i in before if i.mnemonic == "xchg" and i.op_str == "dword ptr [rbx], eax"
            ]
            check(
                draw.address < unlock.address < take.address
                and self.actions(dp, field, guard) == ("unlock",),
                "drawing cleanup",
            )
        elif tag == 39:
            check(
                any(
                    i.mnemonic == "xchg"
                    and i.op_str == "dword ptr [rbx], eax"
                    and i.address > release.address
                    for i in instructions
                ),
                "held until publish returns",
            )
        return f"send {send.address:#x}->{sp:#x} busy {fail.address:#x}->{bp:#x}"

    def outer(self, p, tag, change):
        call, pad = self.site(p)
        step = self.code[pad]
        check(
            step.mnemonic == "mov"
            and step.op_str.startswith("qword ptr [rsp")
            and step.op_str.endswith(", rax"),
            "exception slot",
        )
        inc = self.code[end(step)]
        check(
            inc.mnemonic == "inc" and inc.op_str == "qword ptr [r15 + 0x10]",
            "manager loan",
        )
        j = self.code[end(inc)]
        check(j.mnemonic == "jmp", "Rc join")
        dec = self.code[self.m.dest(j)]
        if dec.mnemonic == "mov":
            check(dec.op_str.startswith("rax, qword ptr [rsp"), "Rc reload")
            dec = self.code[end(dec)]
        check(
            dec.mnemonic == "dec" and dec.op_str in ("qword ptr [r15]", "qword ptr [rax]"),
            "Rc release",
        )
        branch = self.code[end(dec)]
        addr = self.code[end(branch)]
        slow = self.code[end(addr)]
        jump = self.code[end(slow)]
        join = branch.operands[0].imm
        check(
            branch.mnemonic == "jne"
            and addr.mnemonic == "lea"
            and slow.mnemonic == "call"
            and self.m.dest(slow) == self.m.t["slow"]
            and jump.mnemonic == "jmp"
            and self.m.dest(jump) == join,
            "last strong release",
        )
        if tag == 41:
            # The entry uses event tag minus two. Test only the selected cleanup-table arm.
            seq = []
            for _ in range(7):
                i = self.code[join]
                seq.append(i)
                join = end(i)
            check(
                [i.mnemonic for i in seq] == ["mov", "cmp", "ja", "lea", "movsxd", "add", "jmp"]
                and seq[1].op_str == "rcx, 0x45"
                and seq[4].op_str == "rcx, dword ptr [rax + rcx*4]"
                and seq[5].op_str == "rcx, rax"
                and seq[6].op_str == "rcx",
                "cleanup switch",
            )
            check(seq[0].op_str.startswith("rcx, qword ptr [rsp"), "cleanup index reload")
            self.destroy_key(seq[0].op_str.split(", ")[1])
            base = end(seq[3]) + seq[3].disp
            join = base + int.from_bytes(self.m.read(base + 4 * (tag - 2), 4), "little", signed=True)
            if change == "redirect":
                join = seq[2].operands[0].imm
        load = self.code[join]
        check(
            load.mnemonic == "mov"
            and load.op_str == "rdi, " + step.op_str.split(",")[0]
            and self.m.dest(self.code[end(load)]) == self.m.resume,
            "resume join",
        )
        return f"remote {call.address:#x}->{pad:#x}"


def snapshot(m, guard, change):
    # Only the compatibility of the copy and the capacity-error cleanup is claimed.
    body = Body(m, m.copy)
    seq = list(body.code.values())
    [cp] = [i for i in seq if i.mnemonic == "call" and end(i) + i.disp in m.memcpy]
    [lock] = [
        i for i in seq if i.mnemonic == "lock cmpxchg" and i.op_str == "dword ptr [rbx + 0x10], ecx"
    ]
    lock_reg = "rbp" if m.texture == m.copy else "r12"
    [unlock] = [
        i for i in seq if i.mnemonic == "xchg" and i.op_str == "dword ptr [" + lock_reg + "], eax"
    ]
    fail, pad = body.site(m.capacity)
    check(lock.address < fail.address < cp.address < unlock.address, "image code order")
    seq = []
    ptr = pad
    for _ in range(4):
        i = body.code[ptr]
        seq.append(i)
        ptr = end(i)
    check(
        [i.mnemonic for i in seq] == ["mov", "movzx", "mov", "call"]
        and m.guard(m.dest(seq[-1])) == guard,
        "image lock cleanup",
    )
    if m.texture != m.copy:
        check(
            body.code[ptr].mnemonic == "mov" and m.dest(body.code[end(body.code[ptr])]) == m.resume,
            "image guard resume",
        )
        body = Body(m, m.texture)
        _, ptr = body.site(m.copy)
    dec = []
    for _ in range(10):
        i = body.code[ptr]
        ptr = end(i)
        if i.mnemonic == "jmp":
            ptr = m.dest(i)
        elif i.mnemonic == "dec":
            dec.append(i.op_str)
        elif i.mnemonic == "jne":
            break
        else:
            check(i.mnemonic == "mov", "image transfer")
    if change == "reverse":
        dec.reverse()
    check(
        len(dec) == 2
        and dec[0].endswith(" + 0x10]")
        and dec[1] in ("qword ptr [rax]", "qword ptr [rbp]", "qword ptr [rbx]"),
        "image loan before strong",
    )
    lea = body.code[ptr]
    release = body.code[end(lea)]
    check(
        i.mnemonic == "jne" and lea.mnemonic == "lea" and m.dest(release) == m.t["slow"],
        "image Rc release",
    )
    return (
        f"image {m.texture:#x}/{m.copy:#x} memcpy {cp.address:#x} capacity {fail.address:#x}->{pad:#x}"
    )


def run(m, guard, change=None):
    remote = Body(m, m.t["remote"])
    return [
        f"{tag} " + remote.outer(p, tag, change) + " " + Body(m, p).queue(tag, guard, change)
        for tag, p in enumerate(m.methods, 39)
    ] + [snapshot(m, guard, change)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    pinned(LINUX)
    check(set(player_elf_machines(args.player).values()) == {62}, "x86-64 only")
    original = Image(None)
    guard = original.guard(0x400BE0)
    for path in [None, *args.player]:
        m = Image(path) if path else original
        print(path or "original", *run(m, guard), sep="\n")
        if args.negative:
            for change, msg in [
                ("swap", "publish cleanup"),
                ("omit", "borrow cleanup"),
                ("redirect", "resume join"),
                ("reverse", "image loan before strong"),
                ("poison", "mutex guard"),
            ]:
                try:
                    # The PoisonError and ordinary guard cleanups are both 65 bytes.
                    expected = original.guard(0x4014D0) if change == "poison" else guard
                    run(m, expected, change)
                except ValueError as ex:
                    if str(ex) == msg:
                        continue
                    raise
                raise ValueError("control accepted " + change)
            print(
                "rejected pad swap, missing unlock, redirected table, reversed releases, wrong 65-byte drop"
            )


if __name__ == "__main__":
    main()
