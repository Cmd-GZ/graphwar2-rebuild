"""Run the six enum key writers seen in the texture constructor, plus bool/u32 controls."""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from linux_oracle import LinuxOracle, _require
from macos_machine import MachMachine
from macos_symbols import images
from player_machine import Machine, SI, DX


WRITER = "<core::hash::sip::Hasher<core::hash::sip::Sip13Rounds> as core::hash::Hasher>::write"
HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&{}>"
KEYS = (
    (0x47DC00, "graphwar_mode_manager::AxisMode", 4),
    (0x47E020, "graphwar_mode_manager::FunctionMode", 2),
    (0x47E020, "graphwar_turn_manager::TurnMode", 2),
    (0x47DD60, "graphwar_mode_manager::TimeMode", 6),
    (0x47E020, "graphwar_play_screen_control::ViewFunctionMode", 2),
    (0x47EA80, "graphwar_texture_loader::ChatTextures", 3),
    (0x47EF40, "bool", 2),
    (0x47DEC0, "u32", 22),
)
CHANGED = {"AxisMode", "FunctionMode", "TimeMode", "ViewFunctionMode", "ChatTextures"}
SEEDS = ((12345, 45678), (0xFFFFFFFFFFFFFFFF, 5), (0x3210FEDCBA987654, 0x1234567890ABCDEF))


def compare(vm, label, *, reference=None, previous=False):
    writes = []
    result = {}
    arg1, arg2 = vm.args[1:3] if isinstance(vm, MachMachine) else (SI, DX)

    def capture(uc, *_):
        n = uc.reg_read(arg2)
        _require(n in (1, 4, 8), n)
        writes.append(vm.rd(uc.reg_read(arg1), n))

    if isinstance(vm, LinuxOracle):
        vm.trace(0x47F520, capture)
    else:
        sites = vm.sites(WRITER) if isinstance(vm, Machine) else vm.image.names[WRITER]
        for site in sites:
            vm.uc.hook_add(UC_HOOK_CODE, capture, begin=site, end=site)
    state, key = vm.alloc(16), vm.alloc(8)
    for addr, ty, count in KEYS:
        name = ty.split("::")[-1]
        if not isinstance(vm, LinuxOracle):
            crate = "gw2_rebuild" if isinstance(vm, Machine) else "graphwarrust"
            symbol = HASH.format(f"{crate}::{ty}" if "::" in ty else ty)
            addr = vm.one(symbol) if isinstance(vm, Machine) else vm.image.one(symbol)
        differs = previous and name in CHANGED
        expected_width = 1 if ty == "bool" else 4 if ty == "u32" else 8
        width = 1 if differs else expected_width
        for seed in SEEDS:
            vm.wr(state, struct.pack("<QQ", *seed))
            for value in range(count):
                writes.clear()
                size = 4 if ty == "u32" else 1
                vm.wr(key, value.to_bytes(size, "little").ljust(8, b"\xa5"))
                out = vm.invoke(addr, state, key)
                _require(
                    writes == [value.to_bytes(width, "little")], (label, name, hex(addr), value, writes)
                )
                record = (seed, name, value)
                if reference is not None:
                    _require((reference[record] != out) == differs, (label, record))
                result[record] = out
        print(f"{label:8} {name:17} {addr:#x} {width} B x {count} x {len(SEEDS)}")
    _require(len(result) == 129, len(result))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path)
    p.add_argument("--previous", type=Path)
    args = p.parse_args()
    expected = compare(LinuxOracle(), "Linux")
    for name, image in images().items():
        compare(MachMachine(image), name, reference=expected)
    if args.previous:
        compare(Machine(args.previous), "previous", reference=expected, previous=True)
    if args.player:
        compare(Machine(args.player), "player", reference=expected)
    print("OK")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("MachMachine requires Python assertions")
    main()
