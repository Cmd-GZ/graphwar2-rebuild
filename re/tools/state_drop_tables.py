"""Cross-check static cleanup edges in eight stock entries.

This supplementary check uses the generic image reader in broker_panic_scope.
It does not inject panics or execute cleanup landing pads.
"""

import argparse
from broker_panic_scope import Image, ROOT, TARGETS, number, require
from state_drop_platforms import SITES

# Each triple is (call, pad, action). The regular queue drop and table drop
# have cleanup handlers. Dropping the table while unwinding the queue has
# a distinct handler. Mach slow wrappers call their RefCell drop directly.
ROWS = {
    "windows": (
        ((0x6422A, 0x64391, 0), (0x642DA, 0x643DA, 0), (0x643CC, 0x643D3, 1)),
        ((0x141C48, 0x141DC0, 0), (0x141CEB, 0x141E09, 0), (0x141DFB, 0x141E02, 1)),
    ),
    "android": (
        ((0x4B31A0, 0x4B32DC, 0), (0x4B323C, 0x4B3318, 0), (0x4B330C, 0x4B3314, 1)),
        ((0x41C428, 0x41C590, 0), (0x41C4C8, 0x41C5D0, 0), (0x41C5C4, 0x41C5CC, 1)),
    ),
    "x86_64": (
        ((0x7701A, 0x7716B, 0), (0x770BA, 0x771B1, 0), (0x771A5, 0x771AC, 1)),
        ((0x84FDE, 0x8500A, 0),),
    ),
    "arm64": (
        ((0x2B09C, 0x2B1D4, 0), (0x2B138, 0x2B210, 0), (0x2B204, 0x2B20C, 1)),
        ((0x35DB4, 0x35DF4, 0),),
    ),
}


def verify(key, im):
    _, cell, _, slow, _ = SITES[key]
    for entry, rows in zip((cell, slow), ROWS[key], strict=True):
        destinations = []
        for pc, target, action in rows:
            op, arg = im.body(entry)[pc]
            require(op == im.call, pc)
            require(im.pad(entry, pc, action) == target, pc)
            destinations.append(number(arg))
        if len(rows) == 3:
            require(destinations[0] != destinations[1] == destinations[2], entry)
            if entry == cell:
                initial = destinations
            else:
                require(initial == destinations, entry)
        else:
            require(destinations == [cell] and entry == slow, entry)
        print(key, hex(entry), [hex(x) for x in destinations])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    for key, spec in zip(ROWS, TARGETS, strict=True):
        verify(key, Image(ROOT / ".reference", *spec))
    print("PASS 4 images, 8 entries, 20 static landing pad checks")


if __name__ == "__main__":
    main()
