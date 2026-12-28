#!/usr/bin/env python3
"""Read 17 fixture cases and frozen gzip through each guest's load_game and move its own Vec into save_game.
Never persist replay strings or compressed payloads. Run from the repository root.
"""

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import struct
import zlib

from unicorn import UC_HOOK_CODE
from itertools import zip_longest
from replay_storage_pair import (
    Recorder,
    DI,
    SI,
    DX,
    TAG,
    words,
    check,
    OPEN,
    ENCODER,
    scope,
)
from replay_reader_oracle import samples, fixture_data, SNAPSHOT, OUT
from linux_oracle import SHA256
from player_machine import CX, R8, SP

FILE = "<godot_core::gen::classes::file_access::re_export::FileAccess>::"
ARRAY = (
    "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
)
MODULE = "gw2_rebuild::graphwar_replay_reader::"
TAGS = {
    name: int(tag)
    for name, tag, *_ in (
        x.split("\t")
        for x in (OUT.parent / "protocol_field_recount.tsv")
        .read_text()
        .splitlines()[1:]
    )
}


def signature(vm, dest):
    cap, ptr, n = struct.unpack("<3Q", vm.rd(dest, 24))
    check(n <= cap < 100000, "bad event vector")
    result = []
    for i in range(n):
        p = ptr + 80 * i
        x = vm.rq(p)
        tag = x - TAG if x >= TAG else TAGS["GameInfo"]
        result.append((tag, vm.u32(p + 72)))
    return result


UNWRITTEN = b"\xaa" * 24


def inline_split(vm, parse):
    """Locate the newline search and the accumulator passed to RawVec growth."""
    from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call

    end = min(pc for pc, _ in vm.symbols if pc > vm.load)
    code = disasm_x64(vm.rd(vm.load, end - vm.load), vm.load)
    calls = {}
    for i, ins in enumerate(code):
        target = resolve_x64_call(ins, vm.relative_slots)
        if ins.mnemonic == "call" and target:
            calls.setdefault(target[0], []).append(i)

    def single(target):
        sites = calls.get(target, [])
        check(
            len(sites) == 1,
            ("expected one inlined split-loop call", hex(target), len(sites)),
        )
        return sites[0]

    split = single(vm.one("<core::str::pattern::StrSearcher>::new"))
    if vm.rustc_196 and parse not in calls:
        from replay_legacy_sites import register_parser

        wrapper = vm.one(MODULE + "parse_event_line")
        if wrapper in calls:
            # The loop may call its wrapper through a slot on each iteration
            # instead of first loading that slot into a callee-saved register.
            decode = single(wrapper)
        else:
            loaded, invoked = register_parser(vm, code, wrapper)
            check(code[split].address < loaded.address)
            decode = code.index(invoked)
        end = min(pc for pc, _ in vm.symbols if pc > wrapper)
        wrapper_body = disasm_x64(vm.rd(wrapper, end - wrapper), wrapper)
        callees = [
            site[0] for i in wrapper_body
            if i.mnemonic == "call" and (site := resolve_x64_call(i, vm.relative_slots))
        ]
        check(callees.count(parse) == 1, "expected one event decoder in parse_event_line")
    else:
        decode = single(parse)
    grow = single(
        vm.one(
            "<alloc::raw_vec::RawVec<gw2_rebuild::graphwar_game_recorder::EventInfo>>::grow_one"
        )
    )
    check(split < decode < grow, "unexpected inlined line loop")
    arg = code[grow - 1]
    match = re.fullmatch(r"rdi, \[rsp \+ (0x[0-9a-f]+|[1-9][0-9]*)\]", arg.op_str)
    check(arg.mnemonic == "lea" and match, "missing event vector stack slot")
    return code[split].address, int(match[1], 0)


def inflation_entry(m, helper):
    """Return a single entry and its String register, including inlined read_to_string."""
    from campaign_dispatch import calls

    suffix = (
        f"::append_to_string::<{helper}::default_read_to_string"
        "<flate2::gz::read::GzDecoder<&[u8]>>::{closure#0}>"
    )
    if any(name.endswith(suffix) for _, name in m.symbols):
        return m.pick(suffix), DI
    probe = m.one(
        f"{helper}::default_read_to_end::small_probe_read::<flate2::gz::read::GzDecoder<&[u8]>>"
    )
    # The first call passes the fresh String. A later call may see a grown buffer.
    sites = [pc for pc, _, target in calls(m, m.load) if target == probe]
    check(len(sites) == 2 and sites[0] < sites[1], "unexpected decoder probes")
    return sites[0], SI


class Reader(Recorder):
    def __init__(self, path):
        super().__init__(path)
        check(
            self.s.owned and not any("::compress_replay" in s for _, s in self.symbols),
            "expected game writer",
        )
        self.reader, self.dest, self.filename = [self.alloc(24) for _ in range(3)]
        self.wr(self.reader, words(0, 8, 0))
        self.text_register = DI
        self.vector_offset = None
        self.appending = False
        if self.ref:
            self.load = 0x3D7950
            read = self.relative_slots[0x9BAF78]
            index = self.relative_slots[0x9BA960]
            inflate, lines, parse = 0x507F90, 0x3D805A, 0x37BC10
        elif getattr(self.s, "legacy_196", False):
            self.load, read, index = self.s.load, self.s.read, self.s.read_index
            inflate, lines, parse = self.s.inflate, self.s.lines, self.s.parse
            self.vector_offset = self.s.vector_offset
            self.appending = self.vector_offset is None
        else:
            self.load = self.one("<" + MODULE + "GraphwarReplayReader>::load_game")
            read = self.one(FILE + "get_buffer")
            index = self.one(ARRAY + "ffi_index_const")
            helper = "std::io" if self.rustc_196 else "alloc::io::read"
            inflate, self.text_register = inflation_entry(self, helper)
            parse = self.pick(
                "::de::from_trait::<serde_json::read::StrRead, gw2_rebuild::graphwar_game_recorder::EventInfo>"
            )
            self.appending = any(
                n == MODULE + "append_event_lines" for _, n in self.symbols
            )
            if self.appending:
                lines = self.one(MODULE + "append_event_lines")
            elif any(n == MODULE + "parse_event_lines" for _, n in self.symbols):
                lines = self.one(MODULE + "parse_event_lines")
            else:
                lines, self.vector_offset = inline_split(self, parse)
        self.sites_run = dict(
            load=self.load,
            inflate=inflate,
            lines=lines,
            parse=parse,
            save=self.s.save,
            # For an inlined write_all, count the encoder handoff once.
            # Confirm each first run_vec input separately below.
            encoder_ready=self.inline[2] if self.inline else self.s.write,
            finish=self.s.finish,
            serialized=self.s.serde_return,
        )
        stubs = {read: self.get_buffer, index: lambda _: self.packed_addr}
        if not self.ref:
            read_open = self.s.read_open if getattr(self.s, "legacy_196", False) else self.one(FILE + "open::<&alloc::string::String>")
            check((read_open == self.s.open) == self.s.string_path, "unexpected open ABI")
            if read_open != self.s.open:
                stubs[read_open] = self.read_open
        for pc, fn in stubs.items():
            check(pc not in self.hooks, hex(pc))
            self.hooks[pc] = fn
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        for label, pc in self.sites_run.items():
            check(pc not in self.hooks, label)
            self.uc.hook_add(UC_HOOK_CODE, self.visit, label, begin=pc, end=pc)
        if self.inline:
            self.uc.hook_add(
                UC_HOOK_CODE, self.compress, begin=self.s.write, end=self.s.write
            )
        # Invalid UTF-8 and partial gzip failures can leave a String allocation
        # to destroy without ever entering the split loop.
        release = self.one("__rustc::__rust_dealloc")
        self.free = self.hooks[release]
        self.hooks[release] = self.release
        self.uc.ctl_flush_tb()
        self.base, self.fixed = self.heap_ptr, self.blocks.copy()

    def release(self, u):
        if self.reading:
            p = u.reg_read(DI)
            self.free_layouts.append(self.blocks[p])
            if self.text_header and self.rq(self.text_header + 8) == p:
                check(self.blocks[p] == (self.rq(self.text_header), 1))
                self.tracked[p] = "text"
                self.text_header = None
        return self.free(u)

    def compress(self, u, *_):
        size = u.reg_read(DX)
        if self.remaining is None:
            check(size == len(self.plain), "partial initial input")
        else:
            check(size < self.remaining, "input is not advancing")
        check(size > 0 and self.rd(u.reg_read(SI), size) == self.plain[-size:])
        self.remaining = size

    def visit(self, u, pc, _, label):
        self.visits[label] += 1
        if label == "inflate":
            self.log.append("inflate")
            self.text_header = u.reg_read(self.text_register)
            if self.text_register == SI:
                check(self.rd(self.text_header, 24) == words(0, 1, 0), "fresh String")
            for n, align in [(32768, 1), (43784, 8)]:
                [p] = [p for p, shape in self.blocks.items() if shape == (n, align)]
                self.tracked[p] = f"decoder_{n}"
        if label == "lines":
            if self.appending:
                p, size = u.reg_read(DI), u.reg_read(SI)
            else:
                p, size = u.reg_read(SI), u.reg_read(DX)
            if self.appending or self.vector_offset is not None:
                if self.appending:
                    header = u.reg_read(DX)
                else:
                    check(
                        u.reg_read(R8) == 1 and self.rd(u.reg_read(CX), 1) == b"\n",
                        "expected newline separator",
                    )
                    header = u.reg_read(SP) + self.vector_offset
                check(
                    header != self.dest and self.rd(header, 24) == words(0, 8, 0),
                    "expected a local empty event vector",
                )
            check(
                p == self.rq(self.text_header + 8)
                and size == self.rq(self.text_header + 16)
            )
            self.inflated = self.rd(p, size)
        if label == "parse":
            arg = u.reg_read(SI)
            self.parsed.append(self.rd(self.rq(arg), self.rq(arg + 8)))

    def open(self, u):
        # Dispatch the shared &String entry by operation, then check its mode.
        if self.reading:
            check(self.s.string_path, "read through the write-only &str entry")
            return self.read_open(u)
        return super().open(u)

    def read_open(self, u):
        dst, arg = u.reg_read(DI), u.reg_read(SI)
        check(self.reading and u.reg_read(DX) == 1, "replay read mode")
        check(
            self.rd(self.rq(arg + 8), self.rq(arg + 16))
            == b"user://replays/" + self.basename
        )
        self.wr(dst, words(1, self.gdfile, 0x123) if self.open_ok else bytes(24))
        self.log.append("read_open")
        self.tracked[self.rq(u.reg_read(SI) + 8)] = "path"
        return dst

    def get_buffer(self, u):
        check(self.open_ok)
        self.before_copy = set(self.blocks)
        check(self.rq(u.reg_read(SI)) == self.gdfile and u.reg_read(DX) == 10_000_000)
        self.array = u.reg_read(DI)
        self.wr(self.array, bytes(16))
        self.packed_size = len(self.raw)
        self.packed_addr = self.alloc(self.packed_size)
        self.wr(self.packed_addr, self.raw)
        self.log.append("read_buffer")
        return self.array

    def unref(self, u):
        if self.reading:
            self.return_at_unref = self.rd(self.dest, 24)
        return super().unref(u)

    def destroy(self, u):
        if self.reading:
            new = self.blocks.keys() - self.before_copy
            check(len(new) == int(bool(self.raw)))
            if self.raw:
                [p] = new
                check(
                    self.blocks[p] == (len(self.raw), 1)
                    and self.rd(p, len(self.raw)) == self.raw
                )
                self.tracked[p] = "input"
        super().destroy(u)

    def run(self, name, data, open_ok):
        self.visits, self.log, self.parsed = Counter(), [], []
        self.inflated = self.text_header = None
        self.return_at_unref = None
        self.free_layouts = []
        self.reading, self.open_ok, self.raw = True, open_ok, data
        self.basename = name.encode()
        n = len(self.basename)
        p = self.new(n, 1)
        self.tracked[p] = "filename"
        self.wr(p, self.basename)
        self.wr(self.filename, words(n, p, n))
        self.wr(self.dest, UNWRITTEN)
        check(
            self.invoke(self.load, self.dest, self.reader, self.filename) == self.dest
        )
        check(not self.tracked and self.rd(self.reader, 24) == words(0, 8, 0))
        self.reading = False
        read_log = self.log
        returned = self.rd(self.dest, 24)
        cap, ptr, n = struct.unpack("<3Q", returned)
        if open_ok:
            check(self.return_at_unref in (UNWRITTEN, returned))
        else:
            check(self.return_at_unref is None)
        self.published = self.return_at_unref == returned
        tags = signature(self, self.dest)
        if cap:
            check(self.blocks[ptr] == (cap * 80, 8))
        else:
            check(ptr == 8)
        self.wr(self.body, returned)
        self.wr(self.dest, words(0, 8, 0))
        self.remaining = None
        saved = self.step("save")
        if self.inline:
            check(
                (self.remaining is not None) == bool(n),
                "run_vec only for nonempty input",
            )
        check(saved["outcome"] == "return" and not saved["entries"])
        check(saved["capacity"] == cap and self.rq(self.body + 8) == ptr)
        prefix = [*OPEN, *ENCODER, *scope(not n, False), ("len", 0)]
        check(saved["log"][: len(prefix)] == prefix)
        drops = saved["log"][len(prefix) :]
        check(len(drops) == n)
        for (op, tag, state), (expected, _) in zip(drops, tags, strict=True):
            check(op == "drop" and state == self.initial)
            check((tag if tag >= 0 else TAGS["GameInfo"]) == expected)
        # The guest cleared in place. Reclaim its retained Vec in the harness.
        self.wr(self.body, words(0, 8, 0))
        if cap:
            self.discard(ptr, cap * 80, 8)
        check(self.blocks == self.fixed, (name, "live allocations remain"))
        self.frees.clear()
        self.heap_ptr = self.base
        return dict(
            log=read_log,
            capacity=cap,
            tags=tags,
            inflated=self.inflated,
            parsed=self.parsed,
            visits=self.visits,
            plain=self.plain,
            packed=self.payload,
        )


def read_scope(mode, data, text):
    expected = ["read_open"]
    if mode != "missing":
        expected.extend(["read_buffer", "packed_drop", "inflate"])
        if text and mode not in ("plain", "zero"):
            expected.append("drop_text")
        expected.extend(["drop_decoder_32768", "drop_decoder_43784"])
        if data:
            expected.append("drop_input")
        expected.append("file_unref")
    return [*expected, "drop_path", "drop_filename"]


def fixture_cases(original, player, previous=False):
    rows = [r for r in map(json.loads, OUT.read_text().splitlines()) if "case" in r]
    check(len(rows) == 17)
    totals = Counter()
    kinds = set()
    for row, (name, text, mode) in zip(rows, samples(), strict=True):
        check((row["case"], row["text"], row["mode"]) == (name, text, mode))
        data = fixture_data(text, mode)
        ok = mode != "missing"
        ref = original.run(name, data, ok)
        got = player.run(name, data, ok)
        check(
            not original.published and player.published == (previous and ok),
            (name, "return slot at unreference", original.published, player.published),
        )
        check(ref == got, (name, [k for k in ref if ref[k] != got[k]], got["log"]))
        check(ref["log"] == read_scope(mode, data, text), (name, ref["log"]))
        check(ref["plain"] == row["plain"].encode(), name)
        events = [json.loads(s) for s in row["plain"].splitlines()]
        check(
            ref["tags"] == [(TAGS[next(iter(e["event"]))], e["tick"]) for e in events],
            name,
        )
        success = mode in ("gzip", "multi", "garbage")
        check(ref["inflated"] == (text.encode() if success else None), name)
        check(ref["parsed"] == (text.encode().split(b"\n") if success else []), name)
        n = len(ref["tags"])
        expected = Counter(
            load=1,
            inflate=int(ok),
            lines=int(success),
            parse=len(ref["parsed"]),
            save=1,
            serialized=n,
            encoder_ready=1,
            finish=1,
        )
        check(ref["visits"] == expected, (name, ref["visits"]))
        # Report temporary allocation and ABI return slot differences separately
        # from the logical resource lifetime and event results.
        print(
            name, "lines", len(ref["parsed"]), "events", n, "capacity", ref["capacity"]
        )
        layouts = list(zip_longest(original.free_layouts, player.free_layouts))
        diffs = [(i, a, b) for i, (a, b) in enumerate(layouts) if a != b]
        if player.rustc_196:
            check(not diffs, (name, "1.96 read deallocation layouts", diffs))
        if diffs:
            print("  read dealloc (index, original, player)", diffs)
        kinds.update(tag for tag, _ in ref["tags"])
        totals.update(
            cases=1,
            read_frees=len(original.free_layouts),
            jsonl_bytes=len(ref["plain"]),
            reads=int(ok),
            decoded=int(success),
            lines=len(ref["parsed"]),
            events=n,
            packed_bytes=len(ref["packed"]),
            differing_read_layouts=int(bool(diffs)),
            original_return_before_unref=int(original.published),
            player_return_before_unref=int(player.published),
        )
    totals["variants"] = len(kinds)
    check((totals["read_frees"], totals["jsonl_bytes"], len(kinds)) == (148, 7033, 74), totals)
    print("PASS", dict(totals))


def select(all_files):
    truth = [r for r in map(json.loads, OUT.read_text().splitlines()) if "replay" in r]
    guard = json.loads((OUT.parent / "guardrails.json").read_text())["corpus"]
    digests = {
        n: h for h, n in (x.split("  ", 1) for x in guard["files"]) if n.isdigit()
    }
    check(
        len(truth) == len(digests) == 401
        and {r["replay"] for r in truth} == set(digests)
    )
    if not all_files:
        rows = sorted(truth, key=lambda r: (r["count"], r["size"]))
        truth = [
            next(r for r in rows if r["count"] and r["exact"]),
            next(r for r in rows if r["changed"] and not r["exact"]),
            next(r for r in rows if r["count"] >= 300),
        ]
    for row in truth:
        name = row["replay"]
        data = (SNAPSHOT / name).read_bytes()
        check(hashlib.sha256(data).hexdigest() == digests[name], "frozen input hash")
        yield row, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous",
        action="store_true",
        help="Require the historical early handoff at unreference.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--all",
        action="store_true",
        help="Check all 401 frozen files instead of three samples.",
    )
    mode.add_argument(
        "--cases-only",
        action="store_true",
        help="Run the 17 in-memory cases without a snapshot.",
    )
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    check(__debug__, "do not use -O")
    ref, vm = Reader(None), Reader(args.player)
    print("Linux reference", SHA256)
    print("player sites", {k: hex(v) for k, v in vm.sites_run.items()})
    fixture_cases(ref, vm, args.previous)
    if args.cases_only:
        return
    total = Counter()
    union = set()
    for i, (r, data) in enumerate(select(args.all)):
        n = r["count"]
        original = ref.run(r["replay"], data, True)
        built = vm.run(r["replay"], data, True)
        check(
            not ref.published and vm.published == args.previous,
            (i, "return slot at unreference", ref.published, vm.published),
        )
        check(original == built, (i, [k for k in original if original[k] != built[k]]))
        vector = original["tags"]
        raw = gzip.decompress(data)
        check(
            original["inflated"] == raw and original["parsed"] == raw.split(b"\n"),
            ("input lines", i),
        )
        check(original["log"] == read_scope("gzip", data, raw), ("scope", i))
        check(
            len(vector) == n
            and original["visits"]
            == Counter(
                load=1,
                inflate=1,
                lines=1,
                parse=n + 1,
                save=1,
                serialized=n,
                encoder_ready=1,
                finish=1,
            ),
            ("loop visits", i),
        )
        plain, saved = original["plain"], original["packed"]
        old, new = raw.splitlines(), plain.splitlines()
        check(len(old) == len(new) == n)
        changed = 0
        for (tag, tick), a, b in zip(vector, old, new, strict=True):
            row = json.loads(a)
            check(
                row["tick"] == tick and TAGS[next(iter(row["event"]))] == tag,
                "input order",
            )
            if a != b:
                changed += 1
                check(tag == TAGS["FunctionPoints"])

                def normalize(x):
                    return re.sub(rb'"end_x":[-+eE0-9.]+', b'"end_x":X', x)

                check(normalize(a) == normalize(b), "changed field")
        check(
            (changed, len(saved), zlib.crc32(saved), data == saved)
            == (r["changed"], r["size"], r["crc"], r["exact"]),
            "fixture mismatch",
        )
        kinds = {t for t, _ in vector}
        union.update(kinds)
        if i == 2 and not args.all:
            check(len(kinds) >= 10, "insufficient event variety")
        counts = dict(
            files=1,
            events=n,
            changed=changed,
            exact=int(data == saved),
            input_bytes=len(data),
            saved_bytes=len(saved),
            plain_bytes=len(plain),
        )
        if not args.all:
            print(
                "sample",
                i + 1,
                counts,
                "kinds",
                len(kinds),
                "player",
                dict(vm.visits),
                "reference",
                dict(ref.visits),
            )
        total.update(counts)
        if args.all and not (i + 1) % 50:
            print("verified", i + 1, "replays", total["events"], "events", flush=True)
    check(total["files"] == (401 if args.all else 3))
    print("PASS", dict(total), "distinct_kinds", len(union))


if __name__ == "__main__":
    main()
