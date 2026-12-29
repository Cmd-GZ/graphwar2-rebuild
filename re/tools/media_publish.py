"""Run 2.0.60 publication blocks with synthetic strings and Godot calls.

After the save result log, retain both OS comparisons, argument construction,
the Option checks, deferred call sites and final writer sentinel stores. Supply
the names, handles, casts, node lookup, Variant conversion and release sites.
There is no plugin, UI, file, codec or control transfer into the engine.
"""

import argparse
from collections import Counter
from itertools import product
from struct import pack, unpack

import unicorn as u
from capstone import CS_OP_IMM
from android_entity_sites import eq
from root_media_sites import references, instructions
from media_gates import Guest, ROOT, STACK, arm, x86, sources

CROPS = {
    # OS singleton entry: png, clip, summary; first PNG panel check after publication.
    "android": ((0x39CD6C, 0x39E268, 0x39EE80), 0x39CEE4),
    "arm64": ((0x16EE24, 0x1703AC, 0x170FBC), 0x16EFA0),
    "x86_64": ((0x12DB52, 0x12F3DE, 0x13049E), 0x12DD3B),
}
HANDLE = (0x33, 0x1234)
NODE = (0x44, 0x78563412)
NAME = 0x1036000
PATH = 0x1036100
VARIANT = pack("<3Q", 0x56, 0x44, 0x7654)
HOLDERS = ("IOS_album_holder", "Android_mediastore_holder")
SYSTEMS = (
    ("iOS", "iOS"),
    ("Android", "Android"),
    ("iOS", "Android"),
    ("Android", "iOS"),
    ("IOS", "android"),
    ("iOs", "Androie"),
    ("iOS1", "Android1"),
    ("macOS", "macOS"),
)


class Album(Guest):
    def __init__(self, tag, names, reader, rd):
        self.rd = rd
        self.names = names
        super().__init__(tag, names, reader)
        if tag == "android":
            table = 0x1038000
            self.word(0x8AED10, table)
        elif self.arm:
            table = 0x7692E8
        else:
            table = 0x7C9450
        self.word(table + 0x14F0, 1, 1)
        self.word(table + 0x11E0, 0xBA5E)
        self.extra = (
            (arm.UC_ARM64_REG_X4, arm.UC_ARM64_REG_X5)
            if self.arm
            else (x86.UC_X86_REG_R8, x86.UC_X86_REG_R9)
        )
        self.query = set()
        self.deferred = set()
        # Bind each cropped path to its immediately preceding save-line log literal.
        body = instructions(self.arm, reader(self.frame), self.frame)
        sites = []
        for i, ptr in references(self.arm, body):
            for number in (939, 1096, 1022):
                if f"src/graphwar_root_node.rs:{number} - ".encode() in rd(ptr, 42):
                    sites.append((number, body[i].address))
        eq([n for n, _ in sites], [939, 1096, 1022], "media source literals")
        for (_, p), crop in zip(sites, CROPS[tag][0]):
            eq(0 < crop - p < 0x300, True, "literal precedes crop")
            eq("Os as" in names[self.calls[crop].operands[0].imm], True, "OS entry")

    def visit(self, vm, p, size, _):
        if p in self.stops:
            vm.emu_stop()
            return
        if p not in self.calls:
            return
        i = self.calls[p]
        args = [vm.reg_read(z) for z in self.argument + self.extra]
        dest = vm.reg_read(self.sret)
        a, b = args[:2]
        name = self.names.get(i.operands[0].imm, "") if i.operands[0].type == CS_OP_IMM else ""
        result = (0, 0)
        if i.operands[0].type != CS_OP_IMM:
            if self.arm:
                eq(i.op_str, "x8", "GString drop")
                eq(vm.reg_read(arm.UC_ARM64_REG_X8), 0xBA5E, "drop slot")
            else:
                eq(i.op_str, "qword ptr [rax + 0x11e0]", "GString drop")
                eq(self.read(vm.reg_read(x86.UC_X86_REG_RAX) + 0x11E0), 0xBA5E, "drop slot")
            self.events.append("os drop")
        elif "Os as" in name and name.endswith("::singleton"):
            result = HANDLE
        elif name.endswith("::check_rtti"):
            pass
        elif name.endswith("::get_name") and "::Os" in name:
            eq(self.read(a), HANDLE[0], "OS handle")
            self.system = next(self.systems).encode()
            self.events.append("os")
            result = (0x1133, 0)
        elif "GString as core::fmt::Display" in name:
            eq(self.read(a), 0x1133, "OS GString")
            vm.mem_write(NAME, self.system)
            vm.mem_write(self.read(b), pack("<3Q", len(self.system), NAME, len(self.system)))
        elif (
            i.operands[0].imm == {"android": 0x4D93F4, "arm64": 0x174074, "x86_64": 0x1963D0}[self.tag]
        ):
            eq((a, b), (NAME, len(self.system)), "OS String release")
        elif "::base_mut" in name:
            eq(b, ROOT, "root")
            self.guard = a
            self.events.append("base")
            vm.mem_write(a + 24, pack("<2Q", *HANDLE))
        elif name.endswith("::clone"):
            eq(unpack("<2Q", vm.mem_read(a, 16)), HANDLE, "clone")
            result = HANDLE
        elif "::owned_cast" in name:
            eq(tuple(args[0:2] if self.arm else args[1:3]), HANDLE, "cast")
            vm.mem_write(dest, pack("<3Q", 0, *HANDLE))
        elif "::expect" in name:
            eq(unpack("<3Q", vm.mem_read(a, 24)), (0, *HANDLE), "expect")
            result = HANDLE
        elif "::get_node_by_name_rec" in name:
            start = 0 if self.arm else 1
            base, ident, ptr, n = args[start : start + 4]
            eq((base, ident), HANDLE, "search root")
            key = self.rd(ptr, n).decode()
            self.events.append(key)
            self.query.add(p)
            value = int(bool(self.present & (1 << HOLDERS.index(key))))
            vm.mem_write(dest, pack("<3Q", value, *NODE))
        elif "InaccessibleGuard" in name:
            eq(a, self.guard, "same guard")
            self.events.append("release")
        elif "GString as core::str::traits::FromStr" in name:
            eq((a, b), (PATH, len(self.path)), "path slice")
            result = (0x77, 0)
        elif "::Variant" in name and "::from" in name:
            eq(args[0 if self.arm else 1], 0x77, "path GString")
            vm.mem_write(dest, VARIANT)
        elif "::call_deferred" in name:
            start = 0 if self.arm else 1
            obj, ptr, n, argv, argc = args[start : start + 5]
            eq(unpack("<2Q", vm.mem_read(obj, 16)), NODE, "holder")
            eq(argc, 1, "arity")
            eq(bytes(vm.mem_read(argv, 24)), VARIANT, "path variant")
            self.events.append(self.rd(ptr, n).decode())
            self.deferred.add(p)
            vm.mem_write(dest, bytes(24))
        elif "::Variant as" in name and name.endswith("::drop"):
            self.events.append("variant drop")
        elif "Option<graphwarrust::graphwar_video_writer::GraphwarVideoWriter>" in name:
            eq(a, ROOT + 0xC8, "writer address")
            self.events.append("writer drop")
        else:
            raise ValueError(f"{self.tag} {p:#x} unexpected {i.op_str} {name!r}")
        for reg, value in zip(self.result, result):
            vm.reg_write(reg, value)
        vm.reg_write(self.pc, p + size)

    def publish(self, mode, systems, present, trace=None):
        self.initialize(summary=mode == 2, ending=True)
        self.systems = iter(systems)
        self.events = [] if trace is None else trace
        self.present = present
        self.path = b"/virtual/frame." + (b"png" if mode == 0 else b"mp4")
        entries, final = CROPS[self.tag]
        entry = entries[mode]
        end = final if mode == 0 else self.m.reset[mode - 1][1]
        vm = self.vm
        vm.context_restore(self.snapshot)
        self.stops, self.seq = [end], []
        vm.mem_write(PATH, self.path)
        vm.mem_write(STACK - 0x2000, bytes(0x2000))
        vm.reg_write(self.base, ROOT)
        sp = STACK - 0x1000
        vm.reg_write(self.sp, sp)
        if self.arm:
            vm.reg_write(arm.UC_ARM64_REG_X22, ROOT + 0xC8)
            vm.reg_write(arm.UC_ARM64_REG_X27, sp + 0x1B8)
            vm.reg_write(arm.UC_ARM64_REG_X29, sp + (0x110 if self.tag == "android" else 0x350))
            paths = sp + (0x48 if self.tag == "android" else 0x1D8)
        else:
            bp = sp + 0x340
            vm.reg_write(x86.UC_X86_REG_RBP, bp)
            self.word(bp - 0x38, ROOT)
            self.word(bp - 0x50, ROOT + 0xC8)
            paths = bp - 0x258
        vm.mem_write(paths, pack("<2Q", PATH, len(self.path)))
        try:
            vm.emu_start(entry, 0, count=750)
        except u.UcError as ex:
            raise RuntimeError(
                f"{self.tag}: {vm.reg_read(self.pc):#x} {self.events} mode={mode}"
            ) from ex
        eq(vm.reg_read(self.pc), end, "stop")
        expected = []
        for k, system in enumerate(("iOS", "Android")):
            expected.extend(("os", "os drop"))
            if systems[k] == system:
                expected.extend(("base", HOLDERS[k], "release"))
                if present & (1 << k):
                    expected.extend(
                        (
                            "publish_image_to_album" if not mode else "publish_video_to_album",
                            "variant drop",
                            "variant drop",
                        )
                    )
        if mode:
            expected.append("writer drop")
        eq(self.events, expected, (self.tag, mode, systems, present))
        eq(self.seq, [] if mode == 0 else [("reset", 8, self.m.empty)], "reset sequence")
        return self.events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Disable optimization")
    rows = []
    for tag, names, reader, rd in sources():
        a = Album(tag, names, reader, rd)
        events = Counter()
        for k, (mode, sys, present) in enumerate(product(range(3), SYSTEMS, range(4)), 1):
            events.update(a.publish(mode, sys, present))
        eq((len(a.query), len(a.deferred)), (6, 6), "all call sites")
        eq(k, 96, "complete matrix")
        print(tag, k, dict(events))
        if args.negative:
            # Change only the observed event stream; the guest is unchanged.
            class Corrupt(list):
                def __init__(self, omitted):
                    super().__init__()
                    self.omitted = omitted

                def append(self, item):
                    if item != self.omitted:
                        super().append(item)

            for omitted in ("release", "publish_video_to_album", "writer drop"):
                systems = ("iOS", "Android")
                try:
                    a.publish(1, systems, 3, trace=Corrupt(omitted))
                except ValueError as ex:
                    if not str(ex).startswith(str((tag, 1, systems, 3)) + ": got "):
                        raise
                else:
                    raise ValueError(f"accepted missing {omitted}")
            print(tag, "3 corrupt publication traces rejected")
        rows.append(events)
    eq(len(rows), 3, "three originals")
    eq(rows[0], rows[1], "album")
    eq(rows[0], rows[2], "album")


if __name__ == "__main__":
    main()
