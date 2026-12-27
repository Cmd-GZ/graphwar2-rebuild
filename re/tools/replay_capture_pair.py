#!/usr/bin/env python3
"""Check the replay callback's last Sender, file names and rejected Vec.

The real Linux constructor creates a one-sender channel. Transfer that handle
to a synthetic 40-byte button capture in place of constructing a scene tree.
Use the actual vtable, directory collector, reader, sender and destructors.
Supply Godot boundaries, including the directory contents and file bytes.
"""

import argparse
from collections import Counter
from pathlib import Path
from struct import unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from gdext_layout import linux_player_layout
from player_machine import AX, DI, DX, IP, SI, SP
from replay_control_oracle import named, packed
from replay_corpus_pair import Reader, read_scope
from replay_storage_pair import REF, TAG, check, words
from v3_gap_b6_backend_drop import (
    Elf,
    disasm_x64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_x64_call,
)

FILE = "演示-1234567890123456".encode()
NAMES = [b"other", FILE, b"", FILE]
TITLES = ["one", "two", "甲", "four", "five"]
RAW = packed([dict(named(title), tick=i) for i, title in enumerate(TITLES)])
ARGS = "alloc::vec::Vec<gw2_rebuild::graphwar_game_recorder::EventInfo>"
GSTRING = "godot_core::builtin::strings::gstring::GString"
ARRAY = f"<{GSTRING} as godot_core::builtin::collections::packed_array_element::PackedElement>::"
MARKER = 0xABC09234


def eq(a, b):
    check(a == b, (a, b))


class Resume(Exception):
    pass


class Button(Reader):
    def __init__(self, path):
        super().__init__(path)
        if self.ref:
            eq(self.relative_slots[0x9BAC98], 0x3C2530)
            self.callback, self.ctor, cyclic = 0x4C69A0, 0x4C6B40, 0x523410
            scan, clone, send, self.drop_rx = 0x3D76F0, self.rq(0x9BA8F0), 0x3F7770, 0x404750
            table, live, listing = self.rq(0x9BA6B0), 0x14F0, 0x3E9E80
            empty, index, size, destroy, display = map(
                self.rq, (0x9BAF58, 0x9BAF60, 0x9BAF68, 0x9BAF70, 0x9BA8E8)
            )
        else:
            ctl = "::GraphwarReplayScreenControl>"
            self.callback = self.pick(ctl + "::update_replay_list::{closure#0}")
            self.ctor = self.pick(ctl + "::new")
            [cyclic] = {p for p, n in self.symbols if ctl + ">>::new_cyclic_in::" in n}
            scan = self.pick("::GraphwarReplayReader>::load_games")
            clone = self.one("<alloc::string::String as core::clone::Clone>::clone")
            send = self.one(f"<std::sync::mpmc::Sender<{ARGS}>>::send")
            self.drop_rx = self.one(
                f"<std::sync::mpmc::Receiver<{ARGS}> as core::ops::drop::Drop>::drop"
            )
            layout = linux_player_layout(self, path)
            table, live = layout.binding, layout.live
            listing = self.pick("::DirAccess>::get_files_at::<&str>")
            empty, index, size, destroy = (
                self.one(ARRAY + f)
                for f in ("op_is_empty", "ffi_index_const", "op_size", "ffi_destroy")
            )
            display = self.one(f"<{GSTRING} as core::fmt::Display>::fmt")

        [vt] = [k - 32 for k, v in self.relative_slots.items() if v == self.callback]
        self.drop, n, align, self.once, body = unpack("<5Q", self.rd(vt, 40))
        eq((n, align, body), (40, 8, self.callback))
        if self.ref:
            eq((vt, self.drop, self.once), (0x95F150, 0x4DA260, 0x4D9140))
        print(f"table {vt:#x} drop {self.drop:#x} once {self.once:#x} mut {body:#x} send {send:#x}")
        self.wr(table + live, b"\1")
        self.array_names = self.alloc(8 * len(NAMES))
        self.wr(self.array_names, words(*range(1, len(NAMES) + 1)))
        for off, action in ((0x11D8, self.copy_gstring), (0x11E0, lambda _: 0)):
            addr = self.alloc(16)
            self.wr(table + off, words(addr))
            self.stub(addr, action)
        self.stub(cyclic, self.take)
        self.stub(listing, self.listing)
        self.stub(empty, lambda _: 0)
        self.stub(index, lambda _: self.array_names)
        self.stub(size, lambda _: len(NAMES))
        self.stub(destroy, lambda _: 0)
        self.stub(display, self.show)
        self.watch(scan, self.scanning)
        self.watch(clone, self.cloning)
        self.watch(self.load, self.loading)
        self.watch(send, self.sending)
        self.corrupt = False
        self.cleanup(path or REF, send)
        self.uc.ctl_flush_tb()

    def stub(self, pc, fn):
        check(pc not in self.hooks, hex(pc))
        self.hooks[pc] = fn
        self.watch(pc, self._dispatch)

    def watch(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def cleanup(self, path, send):
        elf = Elf(path)
        eh = elf.sec(".eh_frame")
        fdes = parse_elf_eh_frame(elf.data, eh["offset"], eh["size"], eh["addr"])

        def find(pc, callee):
            start, end, lsda = fdes[pc]
            code = disasm_x64(self.rd(start, end - start), start)
            [site] = [
                i
                for i in code
                if i.mnemonic == "call"
                and (target := resolve_x64_call(i, self.relative_slots))
                and target[0] == callee
            ]
            rows = parse_lsda(elf.read(lsda, 1024), start, lsda)
            [(lo, hi, pad, action)] = [r for r in rows if r[0] <= site.address < r[1]]
            check(site.address + site.size <= hi and start <= pad < end and action == 0)
            return site, pad

        call, self.pad = find(self.once, self.callback)
        sent, self.reader_pad = find(self.callback, send)
        self.watch(call.address, self.inject)
        self.after = sent.address + sent.size
        self.watch(self.after, self.result)
        if self.ref:
            eq(
                (call.address, self.pad, sent.address, self.reader_pad),
                (0x4D9147, 0x4D9173, 0x4C6A01, 0x4C6ACF),
            )
            self.watch(0x94B340, self.resuming)
        print(
            f"once call {call.address:#x} cleanup {self.pad:#x} "
            f"send call {sent.address:#x} cleanup {self.reader_pad:#x}"
        )

    def inject(self, u, *_):
        if self.fault:
            self.log.append("inject")
            u.reg_write(AX, MARKER)
            u.reg_write(DX, 0)
            u.reg_write(IP, self.pad)

    def resuming(self, u, *_):
        check(self.fault and u.reg_read(DI) == MARKER)
        self.log.append("resume")
        raise Resume

    def host(self, u, name):
        if name == "_Unwind_Resume":
            self.resuming(u)
        return super().host(u, name)

    def take(self, u):
        self.sender = self.rd(u.reg_read(DI), 16)
        return 0x1100

    def start(self, closed, fault=False):
        eq(self.blocks, self.fixed)
        self.log, self.frees = [], []
        self.fault, self.closed, self.reading = fault, closed, False
        out = self.alloc(24)
        self.invoke(self.ctor, out, 101, 102)
        self.rx = out + 8
        self.channel = c = self.rq(self.rx + 8)
        eq(self.sender, words(1, c))
        eq(self.rd(self.rx, 16), self.sender)
        eq(self.rd(c + 0x180, 16), words(1, 1))
        eq(self.blocks[c], (512, 128))
        self.tracked[c] = "channel"
        self.capture = self.alloc(40)
        name = self.new(len(FILE), 1)
        self.tracked[name] = "capture"
        self.wr(name, FILE)
        self.wr(self.capture, self.sender + words(len(FILE), name, len(FILE)))
        self.name_ptr = name
        self.tx_hook = self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.decrement, begin=c + 0x180, end=c + 0x187
        )
        if closed:
            self.invoke(self.drop_rx, self.rx)
        eq(self.rq(c + 0x188), 1 - closed)
        eq(self.rq(c + 0x80), int(closed))
        eq(self.log, [])

    def decrement(self, u, kind, addr, size, value, _):
        eq((addr, size, self.rq(addr), value), (self.channel + 0x180, 8, 1, 0))
        self.log.append("drop_sender")

    def scanning(self, u, *_):
        self.reader = u.reg_read(DI)
        eq(self.rd(self.reader, 24), words(0, 8, 0))
        self.log.append("reader")

    def listing(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"user://replays/")
        self.log.append("list")
        self.wr(u.reg_read(DI), bytes(16))
        return u.reg_read(DI)

    def copy_gstring(self, u):
        self.wr(u.reg_read(DI), words(self.rq(self.rq(u.reg_read(SI)))))
        return 0

    def show(self, u):
        i = self.rq(u.reg_read(DI)) - 1
        raw = NAMES[i]
        if raw:
            p = self.new(len(raw), 1)
            self.wr(p, raw)
            self.wr(self.rq(u.reg_read(SI)), words(len(raw), p, len(raw)))
        return 0

    def cloning(self, u, *_):
        eq(u.reg_read(SI), self.capture + 16)
        self.filename = u.reg_read(DI)
        n, p, length = unpack("<3Q", self.rd(self.reader, 24))
        eq((n, length), (len(NAMES), len(NAMES)))
        self.tracked[p] = "directory"
        for i, wanted in enumerate(NAMES):
            cap, buf, size = unpack("<3Q", self.rd(p + i * 24, 24))
            eq((cap, size), (len(wanted), len(wanted)))
            if cap:
                eq(self.rd(buf, size), wanted)
                check(buf not in self.tracked)
                self.tracked[buf] = f"file{i}"
        self.log.append("clone")

    def loading(self, u, *_):
        eq((u.reg_read(SI), u.reg_read(DX)), (self.reader, self.filename))
        self.dest = u.reg_read(DI)
        ptr = self.rq(self.filename + 8)
        check(ptr not in self.tracked and self.blocks[ptr] == (len(FILE), 1))
        eq(self.rd(ptr, len(FILE)), FILE)
        self.tracked[ptr] = "filename"
        self.log.append("load")

    def sending(self, u, *_):
        eq((u.reg_read(SI), u.reg_read(DX)), (self.capture, self.dest))
        eq(self.rq(u.reg_read(SP)), self.after)
        self.result_slot = u.reg_read(DI)
        self.header = self.rd(self.dest, 24)
        cap, buf, length = unpack("<3Q", self.header)
        eq((cap, length), (8, 5) if self.open_ok else (0, 0))
        if cap:
            eq(self.blocks[buf], (80 * cap, 8))
            self.tracked[buf] = "events"
        for i in range(length):
            p = buf + 80 * i
            eq((self.rq(p), self.u32(p + 72)), (TAG + 29, i))
            text = self.rq(p + 16)
            eq(self.rd(text, self.rq(p + 24)), TITLES[i].encode())
            self.tracked[text] = f"title{i}"
        self.log.append("send")

    def result(self, u, *_):
        eq(u.reg_read(AX), self.result_slot)
        if self.closed:
            if self.corrupt:
                self.wr(self.result_slot + 16, words(0))
            check(self.rd(self.result_slot, 24) == self.header, "rejected Vec changed")
            eq(self.rq(self.channel + 0x88), 0)
        else:
            eq(self.rq(self.result_slot), TAG if self.rustc_196 else 2 * TAG - 1)
            block = self.rq(self.channel + 0x88)
            eq(self.rd(block, 32), self.header + words(1))
        self.log.append("rejected" if self.closed else "queued")

    def press(self, pc, present):
        self.visits, self.parsed, self.free_layouts = Counter(), [], []
        self.inflated = self.text_header = self.return_at_unref = None
        self.reading, self.open_ok, self.basename, self.raw = True, present, FILE, RAW
        self.invoke(pc, self.capture, 1, 0)
        self.reading = False
        eq(self.visits["load"], 1)
        eq(self.visits["parse"], 6 if present else 0)

    def run(self, mode, closed, present, previous):
        self.start(closed, mode == "cleanup")
        messages = [f"drop_title{i}" for i in range(5)] + ["drop_events"] if present else []
        want = []
        if mode == "cleanup":
            try:
                self.invoke(self.once, self.capture, 1, 0)
            except Resume:
                pass
            else:
                raise AssertionError("expected unwind resume")
            want.append("inject")
        elif mode != "unused":
            self.press(self.once if mode == "once" else self.callback, present)
            want.extend(["reader", "list", "clone", "load"])
            want.extend(read_scope("gzip" if present else "missing", RAW, True))
            want.extend(["send", "rejected" if closed else "queued"])
            if closed:
                want.extend(messages)
            want.extend(["drop_file0", "drop_file1", "drop_file3", "drop_directory"])
            if mode == "mut":
                eq(self.log, want)
                eq(self.rd(self.name_ptr, len(FILE)), FILE)
                eq(self.rq(self.channel + 0x180), 1)
        if mode in ("unused", "mut"):
            self.invoke(self.drop, self.capture)
        self.uc.hook_del(self.tx_hook)
        if not closed:
            eq(self.rq(self.channel + 0x180), 0)
            self.invoke(self.drop_rx, self.rx)
        # In the old build a closed channel dies before the captured name.
        tail = ["drop_sender"] + (["drop_channel"] if closed else [])
        want.extend([*tail, "drop_capture"] if previous else ["drop_capture", *tail])
        if self.fault:
            want.append("resume")
        if not closed:
            want.extend(messages)
            want.append("drop_channel")
        check(self.log == want, ("capture cleanup", self.log, want))
        eq(self.blocks, self.fixed)
        eq(self.tracked, {})
        return list(self.log)

    def negative(self, previous):
        # Require a specific mismatch in a real run with the opposite order.
        try:
            self.run("unused", True, False, not previous)
        except AssertionError as exc:
            key, got, want = exc.args[0]
            eq(key, "capture cleanup")
            ref = ["drop_capture", "drop_sender", "drop_channel"]
            old = ["drop_sender", "drop_channel", "drop_capture"]
            eq((got, want), (old, ref) if previous else (ref, old))
        else:
            raise AssertionError("opposite capture order accepted")
        # Destroy only the length in the guest result, before its first use.
        # This deliberately terminates the last emulation at the mismatch.
        self.corrupt = True
        try:
            self.run("once", True, True, previous)
        except AssertionError as exc:
            eq(exc.args, ("rejected Vec changed",))
        else:
            raise AssertionError("corrupt SendError accepted")
        print("PASS negative controls: opposite order, zeroed SendError length")


def probe(path=None, previous=False, *, negative=False):
    vm = Button(path)
    cases = {}
    for mode in ("unused", "mut", "once", "cleanup"):
        for closed in (False, True):
            for present in (True, False) if mode in ("mut", "once") else (False,):
                try:
                    log = vm.run(mode, closed, present, previous)
                except Exception:
                    print(mode, closed, present, hex(vm.uc.reg_read(IP)), vm.log)
                    raise
                cases[mode, closed, present] = log
    print("PASS", len(cases), "cases", "previous" if previous else "reference order")
    print("closed FnOnce", *cases["once", True, True])
    if negative:
        vm.negative(previous)
    return cases


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__ or not (args.player or args.previous):
        ap.error("provide --player or --previous and run without -O")
    reference = probe(negative=args.negative)
    for path in args.player:
        eq(probe(path, negative=args.negative), reference)
    for path in args.previous:
        old = probe(path, True, negative=args.negative)
        check(all(old[k] != v for k, v in reference.items()))


if __name__ == "__main__":
    main()
