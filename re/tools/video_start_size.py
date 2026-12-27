#!/usr/bin/env python3
"""Run Linux save_clip and save_summary up to GraphwarVideoWriter::new.

Execute the button dispatcher and the Image getter wrappers. Simulate a
successful PlayScreen lookup environment, Godot objects, RTTI, method binds
and ptrcalls in Unicorn. No native loading, permission request or encoder.
--previous requires the historical width/height pair instead of get_size.
"""

import argparse
from pathlib import Path
from struct import pack

from player_machine import CX, DI, DX, SI, SP
from screenshot_lifetime import MASK, equal, words
from video_view_failures import Buttons, Case


# Godot 4.6 scene table indices double as the synthetic method tokens.
METHODS = {
    "get_width": (11539, 0xE8C5525A),
    "get_height": (11540, 0xE8C5525A),
    "get_size": (11541, 0xDBFFEAF0),
}
BY_TOKEN = {index: name for name, (index, _) in METHODS.items()}
SIZES = ((1280, 720), (703, 1091), (0x10005, 0x20003))
CHAIN = "getter chain and writer arguments"
WRITER_RETURN = {"save_clip": 0x3B1B25, "save_summary": 0x3B3C0D}


class Start(Buttons):
    def inline_png(self):
        # Only the Image getters below use the simulated Scene bindings.
        # Reject a stray PNG save instead of installing a second ptrcall map.
        def unexpected(_):
            raise AssertionError("PNG capture during video startup")

        self.hook(self.m.pick("::MediaCaptureHost>::save_png"), unexpected)

    def __init__(self, path=None, verbose=False):
        super().__init__(path, verbose)
        m = self.m
        writer = 0x4F0BB0 if self.original else m.pick("::GraphwarVideoWriter>::new")
        equal(writer in m.hooks, True, "constructor trap")
        m.hooks[writer] = self.writer
        if self.original:
            equal(m.rq(0x9BAA58), 0x8B6FB0, "Image.get_size")
            binding = m.rq(0x9BA6B0)
            main_thread = m.rq(0x9BA6A8)
            rtti = {0x407BD0, 0x888B00}
        else:
            binding = self.layout.binding
            main_thread = m.pick("::BindingStorage>::ensure_main_thread")
            rtti = {pc for pc, n in m.symbols if n.endswith("::Image>>::check_rtti")}
        for pc in rtti:
            if pc in m.hooks:
                m.hooks[pc] = self.rtti
            else:
                self.hook(pc, self.rtti)

        # Run the wrappers down to object_method_bind_ptrcall. For lazy
        # tables, simulate an occupied bucket only for the exact key.
        self.hook(main_thread, lambda u: 0)
        ptrcall = m.alloc(16)
        m.wr(binding + 0x410, words(ptrcall))
        self.hook(ptrcall, self.ptrcall)
        self.lazy = self.original or self.layout.mode == "lazy"
        if self.lazy:
            self.scene = (
                binding + 0x1368 if self.original else self.layout.table("scene")
            )
            m.wr(self.scene, words(1, 0))
            slots = (
                {0x8C68E0}
                if self.original
                else {
                    pc
                    for pc, n in m.symbols
                    if "::lazy_keys::ClassMethodKey," in n
                    and n.endswith(">::rustc_entry")
                }
            )
            equal(bool(slots), True, "scene cache lookup")
            for pc in slots:
                self.hook(pc, self.hit)
        else:
            table = m.alloc(8 * (max(BY_TOKEN) + 1))
            m.wr(self.layout.eager_ptr_slot("scene"), words(table))
            for token in BY_TOKEN:
                m.wr(table + 8 * token, words(token))
        m.uc.ctl_flush_tb()

    def rtti(self, u):
        equal(self.m.rd(u.reg_read(DI), 16), words(3, 3), "Image handle")
        self.add("rtti", self.arg(u, SI, DX))

    def hit(self, u):
        m, key, out = self.m, u.reg_read(DX), u.reg_read(DI)
        equal(u.reg_read(SI), self.scene + 0x50, "scene cache")
        equal(m.rq(self.scene + 8), MASK, "exclusive cache borrow")
        equal(m.rq(key + 8), 5, "class length")
        equal(m.rd(m.rq(key), 5), b"Image", "class")
        length = m.rq(key + 24)
        equal(length in (8, 9, 10), True, "method length")
        method = m.rd(m.rq(key + 16), length).decode()
        token, signature = METHODS[method]
        equal(m.rq(key + 32), signature, "method hash")
        self.add("lookup", method)
        value = m.alloc(8)
        m.wr(value, words(token))
        m.wr(out, words(0, value + 8))
        return out

    def ptrcall(self, u):
        if self.lazy:
            equal(self.m.rq(self.scene + 8), 0, "cache released before ptrcall")
        equal(u.reg_read(SI), 3, "Image receiver")
        method = BY_TOKEN[u.reg_read(DI)]
        self.add("ptrcall", method)
        width, height = self.size
        value = {
            "get_width": pack("<q", width),
            "get_height": pack("<q", height),
            "get_size": pack("<ii", width, height),
        }[method]
        self.m.wr(u.reg_read(CX), value)

    def writer(self, u):
        # Skip the constructor and make Machine._dispatch return directly
        # to the invocation sentinel, without producing or dropping a writer.
        m, sp = self.m, u.reg_read(SP)
        if self.original:
            equal(m.rq(sp), WRITER_RETURN[self.case.command], "writer site")
        equal(m.rq(self.backend + 16), 0, "backend before constructor")
        self.add(
            "writer",
            u.reg_read(SI) & 0xFFFFFFFF,
            u.reg_read(DX) & 0xFFFFFFFF,
            u.reg_read(CX) & 0xFF,
        )
        m.wr(sp, words(m.RET_SENTINEL))

    def observe(self, case, size, previous=False):
        self.size = size
        sample = self.run(case)
        equal(sample.option_failure, False, "successful image")
        # The texture (2) is released before the first upcast. The image
        # (3) must remain live through the call to the constructor.
        tail = [("viewport",), ("texture",), ("image",), ("release", 2)]
        for method in ("get_width", "get_height") if previous else ("get_size",):
            tail.append(("rtti", "upcast_ref"))
            if self.lazy:
                tail.append(("lookup", method))
            tail.extend([("rtti", "validated_object"), ("ptrcall", method)])
        tail.append(("writer", *size, int(case.command == "save_summary")))
        first = sample.events.index(("viewport",))
        equal(sample.events[first:], tuple(tail), CHAIN)
        # Each getter sequence is checked above. Compare the remaining
        # events, writer arguments, log and root state across builds.
        prefix = sample.events[:first]
        equal(
            any(e[0] in ("rtti", "lookup", "ptrcall") for e in prefix),
            False,
            "early getter",
        )
        return sample._replace(events=prefix + sample.events[-1:])


def run(role, probe, reference=None):
    rows = {}
    for command, permit in (("save_clip", 1), ("save_summary", 1), ("save_summary", 0)):
        for prior in (False, True):
            case = Case(command, "", permit=permit, prior=prior)
            for size in SIZES:
                row = probe.observe(case, size, role == "previous")
                if reference is not None:
                    equal(row, reference[case, size], (role, case, size))
                rows[case, size] = row
    methods = "get_width + get_height" if role == "previous" else "get_size"
    print(role, len(rows), "constructor stops,", methods, "verified")
    return rows


def negatives(probe):
    # Each mutation affects only the loaded guest. Check the precise
    # rejected assertion, so an unrelated emulator failure cannot pass.
    m = probe.m
    cases = (
        (0x3B1B1C, "89 c6", "89 d6", "save_clip", "width from height"),
        (0x3B3C04, "01", "00", "save_summary", "wrong summary flag"),
        (0x3B1B04, "e8 c7 60 05 00", "90 " * 5, "save_clip", "missing upcast"),
        (0x3B1AEE, "e8 ed b7 06 00", "90 " * 5, "save_clip", "texture still live"),
        (0x8B7171, "48 8b 33", "48 8d 33", "save_clip", "Image receiver"),
        (0x8B7025, "f0", "f1", "save_summary", "method hash"),
    )
    for pc, before, after, command, label in cases:
        original, change = bytes.fromhex(before), bytes.fromhex(after)
        equal(m.rd(pc, len(change)), original, ("control site", label))
        m.wr(pc, change)
        m.uc.ctl_flush_tb()
        try:
            probe.observe(Case(command, ""), SIZES[0])
        except AssertionError as exc:
            reason = label if label in ("Image receiver", "method hash") else CHAIN
            equal(exc.args[0][0], reason, label)
        else:
            raise AssertionError(("accepted control", label))
        finally:
            m.wr(pc, original)
            m.uc.ctl_flush_tb()
        print("rejected", label)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("the shared video probe requires assertions")
    probe = Start(verbose=args.trace)
    reference = run("reference", probe)
    if args.negative:
        negatives(Start(verbose=args.trace))
    for path in args.previous:
        run("previous", Start(path, args.trace), reference)
    for path in args.player:
        run("player", Start(path, args.trace), reference)


if __name__ == "__main__":
    main()
