"""Inject private ARM64 faults using a 477501f lazy player and a 0.5.5 eager control."""

import argparse
import json
from pathlib import Path
import struct
from unittest import TestCase

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from android_grid import Grid, compare
from android_profile_pair import Session, arm
from android_wav import Audio, OUT, inline_reader, inline_steps, android_text


NOP = 0xD503201F


def remove_call(vm, pc):
    (op,) = struct.unpack("<I", vm.rd(pc, 4))
    if op >> 26 != 0b100101:
        raise AssertionError(("expected BL", hex(pc)))
    vm.wr(pc, struct.pack("<I", NOP))


def grid(path):
    tc = TestCase()
    original = Grid()
    tc.assertEqual(original.run(None), ("ok",))

    def check(events):
        tc.assertEqual(compare(original.events, events, False, None, True), (0, False))

    clean = Grid(path, old_lazy=True)
    tc.assertEqual(clean.run(None), ("ok",))
    check(clean.events)
    pc = min(clean.sites["ref_check"])
    bad = Grid(path, old_lazy=True)
    remove_call(bad, pc)
    tc.assertEqual(bad.run(None), ("ok",))
    with tc.assertRaises(AssertionError) as err:
        check(bad.events)
    _, index, _, want, _, got = err.exception.args[0]
    tc.assertEqual(want[0], "ref_check")
    tc.assertIn(got, [("unref", want[1]), ("reference", want[1])])
    tc.assertEqual(bad.events[:index], clean.events[:index])
    print("rejected missing grid check", hex(pc), "event", index)
    if clean.inline_load:
        # Both stores follow the reachable update call. Dropping just one
        # should leave exactly its corresponding borrow outstanding.
        releases = {
            None: ((20, 0xF9000928), (4, 0xF9000928)),
            22: ((16, 0xF9000B28), (4, 0xF9000928)),
            23: ((16, 0xF9000AC8), (4, 0xF9000AE8)),
            27: ((16, 0xF9000AC8), (4, 0xF9000B68)),
        }[clean.owner_reg]
        for (offset, store), leaked in zip(releases, ((1, 0, 0), (0, 2**64 - 1, 0)), strict=True):
            bad = Grid(path, old_lazy=True)
            pc = bad.end - offset
            tc.assertEqual(bad.rd(pc, 4), struct.pack("<I", store))
            bad.wr(pc, struct.pack("<I", NOP))
            with tc.assertRaises(AssertionError) as failure:
                bad.run(None)
            tc.assertEqual(failure.exception.args[0], (leaked, (0, 0, 0)))
            print("rejected missing grid release", hex(pc), leaked)



def set_arg(vm, i, value):
    vm.uc.reg_write(arm.UC_ARM64_REG_X0 + i, value)


class TamperedWrite(Session):
    def __init__(self, path, stage, change):
        self.stage = stage
        self.change = change
        self.hits = 0
        super().__init__(path)

    def hook(self, linux, android, callback):
        if callback.__name__ != self.stage:
            return super().hook(linux, android, callback)

        def wrapped():
            self.hits += 1
            self.change(self)
            return callback()

        return super().hook(linux, android, wrapped)


def corrupt_utf8(vm):
    # Preserve length and capacity. Check that the guest string itself is compared.
    ptr = vm.arg(1)
    vm.e.wr(ptr, b"N")


def skip_drop(vm):
    vm.text_ptr = None


def inline_store_faults(path):
    original = Session()
    original.run("new")
    expected = original.run("save")
    cases = [
        ("convert", lambda vm: set_arg(vm, 2, vm.arg(2) - 1), "inline text source", "length"),
        ("convert", lambda vm: set_arg(vm, 1, vm.arg(1) + 1), "inline text source", "pointer"),
        ("convert", corrupt_utf8, "payload drift", "byte"),
        ("hit", lambda vm: set_arg(vm, 0, vm.arg(0) + 8), "Scene borrow", "slot"),
        ("hit", lambda vm: vm.e.wq(vm.arg(1) + 32, 0), "store_string key", "hash"),
        ("hit", lambda vm: vm.e.wq(vm.arg(1) + 24, 11), "store_string key", "keylen"),
        ("hit", lambda vm: vm.e.wr(vm.e.rq(vm.arg(1)), b"f"), "store_string name", "class"),
        ("hit", lambda vm: vm.e.wr(vm.e.rq(vm.arg(1) + 16), b"S"), "store_string name", "method"),
        ("dispatch", lambda vm: set_arg(vm, 0, 1), "ptrcall target", "method bind"),
        ("dispatch", lambda vm: set_arg(vm, 1, 2), "ptrcall target", "object"),
        ("dispatch", lambda vm: vm.e.wq(vm.e.rq(vm.arg(2)), 0), "ptrcall argument", "token"),
        (
            "dispatch",
            lambda vm: setattr(vm, "inline_phase", None),
            "unexpected ptrcall",
            "reordered",
        ),
        ("dispatch", skip_drop, "payload drift", "missing release"),
    ]
    for stage, change, msg, label in cases:
        vm = TamperedWrite(path, stage, change)
        vm.run("new")
        try:
            result = vm.run("save")
            assert result == expected, "payload drift"
        except AssertionError as err:
            assert str(err) == msg and vm.hits == 1, (stage, label, err, vm.hits)
            print(f"Rejected {stage} {label} ({msg})")
        else:
            raise AssertionError(("accepted", stage, label, vm.hits))
    print(f"{len(cases)} inlined store faults rejected")


def profile(path, eager, *, require_inline):
    tc = TestCase()
    with tc.assertRaisesRegex(ValueError, "expected lazy, found eager"):
        Session(eager, old_lazy=True)
    text = "name: Alice\n"
    with tc.assertRaisesRegex(AssertionError, "unexpected RefCounted check"):
        Session(path, old_lazy=False).run("new", file=text)

    clean = Session(path, old_lazy=True)
    clean.run("new", file=text)
    [(pc, count)] = clean.ref_calls.items()
    clean.run("save")
    if require_inline:
        tc.assertEqual(clean.inline_writes, 1)
    if clean.inline_writes:
        inline_store_faults(path)
    tc.assertEqual(count, 1)
    bad = Session(path, old_lazy=True)
    remove_call(bad.e, pc)
    with tc.assertRaisesRegex(AssertionError, "missing RefCounted check"):
        bad.run("new", file=text)
    print("rejected both wrong modes and missing profile check", hex(pc))


def reader_faults(path, row, ctl, clean):
    """The standalone decoder takes the copied slice directly in x0 and x1."""
    tc = TestCase()
    (release,) = clean.rets["ffi_destroy"]
    (read,) = clean.rets["read"]
    (reader,) = [pc for pc, name in clean.site.items() if name == "read"]
    (destroy,) = [pc for pc, name in clean.site.items() if name == "ffi_destroy"]
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    for kind, pc, expected, replacement, detail in [
        ("missing release", release, ("bl", f"#{destroy:#x}"), NOP, "missing engine buffer drop"),
        (
            "wrong RIFF source",
            read - 8,
            ("mov", "x0, x21"),
            0xAA1F03E0,
            "WAV input buffer lifetime",
        ),
        ("wrong WAV length", read - 4, ("mov", "x1, x20"), 0xAA1F03E1, "unexpected WAV byte count"),
        ("bad magic", reader + 0x9C, ("mov", "w9, #0x4952"), 0x52800009, None),
    ]:
        session = Audio(path)
        vm = session.vm
        ((_, _, op, args),) = decoder.disasm_lite(vm.rd(pc, 4), pc)
        tc.assertEqual((op, args), expected)
        vm.wr(pc, struct.pack("<I", replacement))
        with tc.assertRaises(AssertionError) as got:
            session.case(row, ctl)
        if detail:
            tc.assertIn(detail, str(got.exception))
        else:
            actual, baseline = got.exception.args[0]
            tc.assertEqual(actual[-4:], ["read", "stderr", "stderr", "unwrap"])
            tc.assertEqual(baseline, clean.events)
        print("rejected", kind, hex(pc))


def inline_faults(path, row, ctl):
    tc = TestCase()
    zero_arg = 0xAA1F03E1
    for kind, delta, op, detail in [
        ("missing release", -0x3C, NOP, "missing engine buffer drop"),
        ("wrong RIFF source", 0x18, zero_arg, "wrong RIFF input"),
        ("wrong inline slice", -0x28, NOP, "unexpected inline WAV slice"),
        ("bad magic", 0x40, NOP, "unexpected inline WAV reader"),
    ]:
        session = Audio(path)
        vm = session.vm
        pc = session.inline_read + delta
        (initial,) = struct.unpack("<I", vm.rd(pc, 4))
        tc.assertNotEqual(initial, op)
        if kind == "missing release":
            tc.assertEqual(initial >> 26, 0b100101)
        vm.wr(pc, struct.pack("<I", op))
        with tc.assertRaisesRegex(AssertionError, detail):
            if kind == "bad magic":
                (size,) = [n for p, n, _ in android_text(vm) if p == session.new and n]
                site = {name: pc for pc, name in session.site.items()}
                inline_reader(vm, session.new, size, site["ffi_destroy"], site["collect"])
            else:
                session.case(row, ctl)
        print("rejected", kind, hex(pc))


def iterator_faults(path, row, ctl, clean):
    """Verify each inlined bound and both increments in private emulator memory."""
    tc = TestCase()
    head, allocated, back = clean.inline_steps
    vm = clean.vm
    (collect,) = [pc for pc, name in clean.site.items() if name == "collect"]
    (size,) = [n for p, n, _ in android_text(vm) if p == collect and n]
    (sample,) = [
        pc for pc, name in clean.names.items() if name == "<i16 as hound::Sample>::read::<&[u8]>"
    ]
    for pc, message in (
        (head, "ambiguous WAV sample bounds"),
        (allocated, "ambiguous WAV sample bounds"),
        (back, "ambiguous WAV sample bounds"),
        (head + 4, "wrong empty WAV branch"),
        (allocated + clean.step_bounds[allocated][2], "missing WAV exit branch"),
        (back + 4, "missing WAV exit branch"),
    ):
        saved = vm.rd(pc, 4)
        try:
            vm.wr(pc, struct.pack("<I", NOP))
            with tc.assertRaisesRegex(AssertionError, message):
                inline_steps(vm, collect, size, sample)
        finally:
            vm.wr(pc, saved)
        print("rejected missing inline bound or branch", hex(pc))
    tc.assertEqual(inline_steps(vm, collect, size, sample), clean.step_bounds)
    for pc, expected in ((head + 24, 0xB9001408), (back + 24, 0xB9001688)):
        session = Audio(path)
        tc.assertEqual(session.vm.rd(pc, 4), struct.pack("<I", expected))
        session.vm.wr(pc, struct.pack("<I", NOP))
        with tc.assertRaisesRegex(AssertionError, "unexpected WAV sample index"):
            session.case(row, ctl)
        print("rejected missing inline increment", hex(pc))


def wav(path):
    row = json.loads(OUT.read_text().splitlines()[0])
    ctl = json.loads(OUT.with_name("audio_control_truth.jsonl").read_text().splitlines()[0])
    tc = TestCase()
    clean = Audio(path)
    clean.case(row, ctl)
    if clean.inline_steps:
        iterator_faults(path, row, ctl, clean)
    if clean.inline_read:
        inline_faults(path, row, ctl)
    else:
        reader_faults(path, row, ctl, clean)

    session = Audio(path)
    vm = session.vm
    (target,) = [p for p, name in session.names.items() if name == "__rustc::__rust_dealloc"]
    (size,) = [n for p, n, _ in android_text(vm) if p == session.new and n]
    (released,) = clean.rets["free"]
    for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
        vm.rd(session.new, size), session.new
    ):
        if op == "ret":
            raise AssertionError("no successful deallocation before return")
        # A temporary argument may also be dropped on a different branch.
        if (op, args) == ("bl", f"#{target:#x}") and pc == released:
            break
    else:
        raise AssertionError("missing deallocation")
    remove_call(vm, pc)
    with tc.assertRaises(AssertionError) as got:
        session.case(row, ctl)
    actual, expected = got.exception.args[0]
    tc.assertEqual(actual + ["free"], expected)
    print("rejected missing deallocation", hex(pc))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--player", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--eager", type=Path, help="0.5.5 eager control for a 477501f --player")
    mode.add_argument(
        "--old-lazy", type=Path, action="append", help="477501f player with a 0.5.5 --player"
    )
    parser.add_argument(
        "--require-inline-store",
        action="store_true",
        help="require an inlined store_string ptrcall in every lazy player",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    eager, players = (args.eager, [args.player]) if args.eager else (args.player, args.old_lazy)
    for candidate in players:
        grid(candidate)
        profile(candidate, eager, require_inline=args.require_inline_store)
        wav(candidate)


if __name__ == "__main__":
    main()
