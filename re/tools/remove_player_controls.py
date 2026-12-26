"""Exercise the site checker on in-memory copies, after the specimen SHA guard."""

import argparse
from dataclasses import replace
from pathlib import Path
import struct

from remove_player_sites import PINS, Probe, specimens


def controls(img):
    p = Probe(img)
    p.check(True)
    entry, first, empty, again, restore, _ = PINS[img.name]

    def altered(dest, src):
        off = dest - entry
        new = img.body[:off] + src + img.body[off + len(src) :]
        if new == img.body:
            raise ValueError("unchanged control")
        return replace(img, body=new)

    def word(pc):
        return img.body[pc - entry : pc - entry + 4]

    yield "first store", altered(first, word(empty))
    yield "empty restore", altered(empty, word(first))
    yield "second store", altered(again, word(empty))
    if img.name == "mac-x64":
        # rcx holds b+1 on entry but reloads b at the end. Change the spill source.
        yield "restore reload", altered(restore - 1, bytes([(-0x38) % 256]))
    else:
        yield "restore store", altered(restore, word(first))
    if p.arm:
        branch = struct.pack("<I", 0x14000000 | ((again - empty - 4) // 4))
    else:
        branch = b"\xe9" + struct.pack("<i", again - empty - 9)
    yield "empty redirects into scan", altered(empty + 4, branch)
    for line in [334, 335, 340, 554]:

        def changed(slot, line=line):
            path, found, col = img.location(slot)
            return path, found, col + int(line == found)

        yield f"wrong column at {line}", replace(img, location=changed)

    def wrong_width(pc, n):
        data = img.read(pc, n)
        if p.arm:
            old, new = struct.pack("<I", 0x52800082), struct.pack("<I", 0x52800102)
        else:
            old, new = struct.pack("<I", 4), struct.pack("<I", 8)
        if data.count(old) != 1:
            raise RuntimeError("ambiguous input length")
        return data.replace(old, new)

    yield "eight-byte hash write", replace(img, read=wrong_width)


def inspect_split(binary):
    from remote_server_lifetime import Room, audit, check_split_remove, solo

    rows = audit(binary, solo, False, expect_split=True)
    [diff] = [row for row in rows if not row["equal"]]
    ref = dict(tag=12, ops=diff["original"])
    entries = diff["player"]
    room = Room(binary, 78901)
    check_split_remove(ref, dict(tag=12, ops=entries), room)

    # Mutate trace values or order, leaving executable code and the input file alone.
    cases = {}
    for label, i, j in [
        ("overlap", -8, -7),
        ("queue between reads", -7, -5),
        ("early release", -5, -3),
        ("release before access check", 0, 7),
    ]:
        rows = list(entries)
        rows[i], rows[j] = rows[j], rows[i]
        cases[label] = rows
    cases["extra writes"] = entries[:-7] + entries[-9:-7] + entries[-7:]
    for label, rows in cases.items():
        try:
            check_split_remove(ref, dict(tag=12, ops=rows), room)
        except AssertionError:
            continue
        raise RuntimeError(("accepted incorrect removal", label))
    print("split player", len(cases), "rejected", ", ".join(cases))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split",
        type=Path,
        help="Also verify a build with separate owner and leader borrows.",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for image in specimens():
        rejected = []
        for key, bad in controls(image):
            try:
                Probe(bad).check(False)
            except ValueError:
                rejected.append(key)
            else:
                raise RuntimeError((image.name, key))
        print(image.name, len(rejected), "rejected", ", ".join(rejected))
    if args.split:
        inspect_split(args.split)
