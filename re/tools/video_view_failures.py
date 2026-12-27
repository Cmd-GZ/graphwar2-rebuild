#!/usr/bin/env python3
"""Test save_clip and save_summary before video construction on Linux x86-64.

Run each ELF's root button dispatcher and PlayScreen lookup under Unicorn.
The synthetic panel and display are independent of the map key. Substitute
Godot's three getters and stop at Option::unwrap_failed without unwinding.
The game ELFs run only in guest memory. No media output or display.
Supply the matching Rust source with --source when testing a player built
from a different tree. Use --shared for the older common getter function.
"""

import argparse
import struct
from pathlib import Path
from typing import NamedTuple

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from linux_oracle import REPO_ROOT
from player_machine import AX, DI, DX, IP, SI, SP
from screenshot_lifetime import Control, Probe, equal, words


VIEWS = (
    ("viewport", 0x9BA8A0, "::Node>::get_viewport", 60),
    ("texture", 0x9BA8A8, "::Viewport>::get_texture", 83),
    ("image", 0x9BA8B0, "::Texture2D>::get_image", 104),
)
LINES = {"save_clip": 573, "save_summary": 537}
SOURCE = REPO_ROOT / "src/graphwar_root_node.rs"
CHAIN = ".get_viewport().unwrap().get_texture().unwrap().get_image().unwrap()"
PRIOR = 57


class Case(NamedTuple):
    command: str
    failure: str
    panel: bool = True
    permit: int = 1
    prior: bool = False
    other_screen: bool = False


class Sample(NamedTuple):
    events: tuple
    control: Control
    summary: int
    option_failure: bool
    logs: tuple


class Buttons(Probe):
    def __init__(self, path=None, verbose=False):
        super().__init__(path)
        m = self.m
        self.verbose = verbose
        self.backend = m.alloc(0x550)
        equal(self.hi - self.root, 0x1500, "requires video-codecs")
        for name, slot, suffix, _ in VIEWS:
            pc = m.rq(slot) if self.original else m.pick(suffix)
            success = m.hooks[pc]

            def get(u, name=name, success=success):
                success(u)
                if self.case.failure == name:
                    m.wr(u.reg_read(DI), bytes(24))

            m.hooks[pc] = get
        if self.original:
            for pc in (0x445370, 0x3B1A11, 0x3B3AF6, 0x3B425C):
                m.uc.hook_add(UC_HOOK_CODE, self.map_path, begin=pc, end=pc)
        panic = (
            m.rq(0x9BA870) if self.original else m.one("core::option::unwrap_failed")
        )
        m.uc.hook_add(UC_HOOK_CODE, self.stop_unwrap, begin=panic, end=panic)
        writer = 0x4F0BB0 if self.original else m.pick("::GraphwarVideoWriter>::new")
        self.hook(writer, self.unexpected)
        suffix = "::drop_glue::<core::option::Option<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>>"
        drops = (
            {0x3B7860}
            if self.original
            else {p for p, n in m.symbols if n.endswith(suffix)}
        )
        assert drops, suffix
        for pc in drops:
            self.hook(pc, self.unexpected)
        for start, end in (
            (0xC8, 0x15C7),
            (0x15C8, 0x15DB),
            (0x16FC, 0x16FF),
            (0x1702, 0x1703),
        ):
            m.uc.hook_add(
                UC_HOOK_MEM_WRITE,
                self.write,
                begin=self.root + start,
                end=self.root + end,
            )
        m.uc.ctl_flush_tb()

    def screen_map(self, hash_one):
        # Keep a populated map without PlayScreen in addition to the empty map.
        super().screen_map(hash_one)
        m = self.m
        key = m.alloc(8)
        m.wr(key, b"MainMenu")
        code = m.invoke(hash_one, self.hi + 0x158, key, 8)
        ctrl = self.other = m.alloc(8 * 40 + 24) + 8 * 40
        m.wr(ctrl, bytes([255]) * 24)
        i = code & 7
        for offset in (0, 16):
            m.wr(ctrl + i + offset, bytes([code >> 57]))
        m.wr(ctrl - 40 * (i + 1), words(8, key, 8, 61, 62))

    def map_path(self, u, pc, *_):
        m = self.m
        self.path.append(pc)
        if pc == 0x445370:
            equal(u.reg_read(DI), self.root + 0x1638, "screen map receiver")
            equal(self.arg(u, SI, DX), "PlayScreen", "lookup key")
            equal(m.rq(u.reg_read(SP)), self.lookup_return, "lookup call site")
        elif pc == self.lookup_return:
            equal(
                u.reg_read(AX) == 0, self.case.failure == "screen", "absent PlayScreen"
            )
        if self.verbose:
            print(f"  {pc:#x} original screen branch")

    def unexpected(self, u):
        raise AssertionError(
            ("unexpected writer construction or drop", self.case, hex(u.reg_read(IP)))
        )

    def add(self, *event):
        if self.verbose:
            print(f"  {self.m.uc.reg_read(IP):#x}", event)
        self.events.append(event)

    def write(self, u, access, address, size, value, data):
        self.add(
            "write", hex(address - self.root), size, value & ((1 << (8 * size)) - 1)
        )

    def record(self, *call):
        self.add(*call)

    def stop_unwrap(self, u, *_):
        m = self.m
        location = u.reg_read(DI)
        ptr, length, line, column = struct.unpack("<QQII", m.rd(location, 24))
        equal(m.rd(ptr, length), b"src/graphwar_root_node.rs", "Option::unwrap source")
        if self.verbose:
            print(f"  Location {location:#x} src/graphwar_root_node.rs:{line}:{column}")
        self.location = (line, column)
        self.location_ptr = location
        self.add("unwrap")
        u.reg_write(IP, m.RET_SENTINEL)
        u.emu_stop()

    def run(self, case):
        if self.verbose:
            print(case)
        self.case = case
        self.reset(panel=case.panel, screen=case.failure != "screen", plane=False)
        self.events = []
        self.path = []
        self.lookup_return = 0x3B1A11 if case.command == "save_clip" else 0x3B3AF6
        self.times = iter([(100, 0)])
        self.permit = case.permit
        self.location = None
        m, r, b = self.m, self.root, self.backend
        if case.other_screen:
            m.wr(self.hi + 0x138, words(self.other, 7, 6, 1))
        m.wr(b, words(2, 1, 0, 1))
        m.wr(b + 0x1F8, words(1))
        m.wr(r + 0x1668, words(b))
        m.wr(r + 0x16FC, struct.pack("<I", PRIOR))
        m.wr(r + 0xC8, words(64))
        if case.prior:
            m.wr(r + 0x15C8, struct.pack("<IIQI", 1, 7, 119, 11))
            m.wr(r + 0x1702, b"\1")
        command = case.command.encode()
        m.wr(self.command, command)
        m.invoke(self.button, r, self.command, len(command))
        if self.original:
            path = [0x445370, self.lookup_return]
            if case.failure == "screen":
                path.append(0x3B425C)
            equal(self.path, path, case)
        equal((m.rq(b), m.rq(b + 16), m.rq(self.panel + 16)), (2, 0, 0), "borrows")
        equal(
            (m.rq(r + 0xC8), m.u32(r + 0x16FC)), (64, PRIOR), "prior writer and target"
        )
        sample = Sample(
            tuple(self.events),
            self.control(),
            m.rd(r + 0x1702, 1)[0],
            bool(self.location),
            self.logs(),
        )
        if self.verbose:
            print(" ", sample)
        return sample


def cases():
    for command in LINES:
        for permit in (1, 0) if command == "save_summary" else (1,):
            for panel in (True, False):
                for prior in (False, True):
                    for other in (False, True):
                        yield Case(command, "screen", panel, permit, prior, other)
            for name, *_ in VIEWS:
                yield Case(command, name, permit=permit)


def validate_reference(case, sample, location):
    armed = case.command == "save_summary"
    events = []
    logs = ()
    if armed:
        events.extend(
            [
                ("write", "0x15c8", 8, 0x100000001),
                ("write", "0x1702", 1, 1),
                ("permission", case.permit),
            ]
        )
        if not case.permit:
            events.extend([("system",), ("write", "0x1703", 1, 1)])
            logs = (
                "[2025-01-01 00:00:00.456 UTC] src/graphwar_root_node.rs:532 - Waiting for permissions.",
            )
    if case.failure != "screen":
        for name, _, _, column in VIEWS:
            events.append((name,))
            if case.failure == name:
                equal(location, (LINES[case.command], column), case)
                break
        events.append(("unwrap",))
    control = Control(
        1 if armed else (7 if case.prior else None),
        1 - case.permit,
        (119, 11) if case.prior else None,
    )
    expected = Sample(
        tuple(events), control, int(armed or case.prior), case.failure != "screen", logs
    )
    equal(sample, expected, ("Linux reference", case))


def negative_control(case, reference):
    """The previous player handled a missing key as a recoverable display error."""
    if case.failure != "screen":
        return reference
    events = list(reference.events)
    if case.panel:
        events.extend([("clear",), ("debug", "No viewport image")])
    events.extend(
        [
            ("instant", (100, 0)),
            ("write", "0x15d0", 8, 103),
            ("write", "0x15d8", 4, 0),
        ]
    )
    if case.panel:
        events.append(("enable",))
    events.extend(
        [
            ("write", "0x15c8", 4, 0),
            ("write", "0x1702", 1, 0),
            ("write", "0x16fc", 4, PRIOR),
            ("write", "0x15c8", 4, 0),
            ("write", "0x15cc", 4, reference.control.countdown or 0),
        ]
    )
    return Sample(
        tuple(events),
        Control(None, reference.control.waiting, (103, 0)),
        0,
        False,
        reference.logs,
    )


def check_sites(locations, source=None):
    """Check the two unwrap chains, allowing line shifts and indentation."""
    equal(
        locations["save_summary", "viewport"][0]
        < locations["save_clip", "viewport"][0],
        True,
        "separate summary before clip",
    )
    lines = source.read_text(encoding="utf-8").splitlines() if source else None
    for command in LINES:
        line, first = locations[command, "viewport"]
        for name, _, _, column in VIEWS:
            row, col = locations[command, name]
            equal(row, line, (command, name, "single expression line"))
            equal(col - first, column - VIEWS[0][3], (command, name, "unwrap spacing"))
        if lines is not None:
            start = first - 1 - CHAIN.index("unwrap")
            equal(
                0 < line <= len(lines) and start >= 0, True, (command, "source range")
            )
            equal(
                lines[line - 1][start : start + len(CHAIN)],
                CHAIN,
                (command, "source chain"),
            )


def negative_sites(probe, samples, locations):
    # Change only the Location payloads of the original in guest memory.
    line, column = locations["save_clip", "texture"]
    for reason, replacements in (
        (
            "separate summary before clip",
            {n: locations["save_summary", n] for n, *_ in VIEWS},
        ),
        (
            ("save_clip", "texture", "single expression line"),
            {"texture": (line + 1, column)},
        ),
        (("save_clip", "texture", "unwrap spacing"), {"texture": (line, column + 1)}),
    ):
        changed = locations.copy()
        for name, point in replacements.items():
            case = Case("save_clip", name)
            equal(probe.run(case), samples[case], case)
            address = probe.location_ptr + 16
            payload = probe.m.rd(address, 8)
            try:
                probe.m.wr(address, struct.pack("<II", *point))
                equal(probe.run(case), samples[case], case)
                equal(probe.location, point, case)
                changed[case.command, name] = probe.location
            finally:
                probe.m.wr(address, payload)
        try:
            check_sites(changed)
        except AssertionError as exc:
            equal(exc.args[0][0], reason, "negative control")
            print("rejected", reason)
        else:
            raise AssertionError(("accepted altered locations", reason))


def run(role, probe, reference=None, *, source=SOURCE, negative=False):
    samples, locations = {}, {}
    differences = 0
    for case in cases():
        sample = samples[case] = probe.run(case)
        if role == "reference":
            validate_reference(case, sample, probe.location)
        else:
            original = reference[case]
            expected = (
                negative_control(case, original) if role == "previous" else original
            )
            equal(sample, expected, (role, case))
            differences += sample != original
        if sample.option_failure:
            key = case.command, case.failure
            equal(locations.setdefault(key, probe.location), probe.location, key)
    groups = {}
    for command in LINES:
        sites = groups[command] = [locations[command, name] for name, *_ in VIEWS]
        equal(len(set(sites)), 3, (role, command, "distinct Option failure sites"))
        exact = [col for _, col in sites] == [v[3] for v in VIEWS]
        print(
            role,
            command,
            "viewport/texture/image locations",
            sites,
            f"exact_columns={exact}",
        )
    missing = sum(c.failure == "screen" for c in samples)
    equal((missing, len(samples) - missing), (24, 9), (role, "case counts"))
    print(
        role, missing, "missing keys,", len(samples) - missing, "Option stops verified"
    )
    if reference is not None:
        equal(differences, missing if role == "previous" else 0, role)
        print(role, differences, "event/state/log differences from Linux reference")
    if role == "shared":
        clip = groups["save_clip"]
        equal(groups["save_summary"], clip, (role, "shared unwrap sites"))
        first, column = clip[0]
        equal(clip, [(first + i, column) for i in (0, 2, 4)], "shared lines")
    elif role != "previous":
        check_sites(locations, source if role == "player" else None)
        print(role, "separate save_summary and save_clip locations verified")
    if negative:
        negative_sites(probe, samples, locations)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--negative", action="store_true", help="alter reference locations in memory"
    )
    parser.add_argument("--source", type=Path, default=SOURCE)
    for role, help_text in (
        ("previous", "old video build with changed missing-key behavior"),
        ("shared", "historical video build with shared unwrap sites"),
        ("player", "strict unstripped video build with matching source"),
    ):
        parser.add_argument(
            "--" + role, type=Path, action="append", default=[], help=help_text
        )
    parser.add_argument(
        "--trace", action="store_true", help="print PCs, locations and root state"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    reference = run("reference", Buttons(verbose=args.trace), negative=args.negative)
    for role in ("previous", "shared", "player"):
        for path in getattr(args, role):
            run(role, Buttons(path, args.trace), reference, source=args.source)


if __name__ == "__main__":
    main()
