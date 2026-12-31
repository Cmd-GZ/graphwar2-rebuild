"""Recompute the game's room worker locations independently of the source tree."""

from argparse import ArgumentParser
from collections import Counter
import gc
from pathlib import Path
from struct import pack, unpack
from unicorn import UcError
from desktop_history_vm import Image, local_image
from itch_reference import require
from pending_state_history import check_platform, check_producer
from room_registration_history import calls, originals
from room_writer_sites import locate, FILENAME
from opening_history import AND

TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_worker_sites.tsv"
HEADER = (
    "build",
    "arch",
    "entry",
    "extent",
    "count",
    "locations",
    "name_check",
    "connection_check",
)
PROFILES = ("linux96", "linux99", "win96", "arm96", "arm99")
TARGET = tuple(
    """
219:17 220:17 221:17 222:17 223:17 224:17 225:17 226:17 227:17 228:17 229:17 230:17 231:17 232:17 233:17 234:17 235:17 236:17 237:17 238:17
320:45 320:90 322:29 323:30 330:47 339:47 339:97 340:28 351:41 351:86 352:41 358:43 358:90 359:43
366:54 366:111 367:53 369:47 369:97 370:45 385:74 385:131 386:71 392:75 394:62 394:112 395:43
398:61 398:106 399:61 399:106 400:61 400:106 401:42 402:42 403:42 404:42 405:42 406:62 406:112
407:43 408:43 409:43 427:49 428:66 429:18
""".split()
)
EARLY = tuple(
    """
197:17 198:17 198:168 199:17 200:17 201:17 202:17 203:17 204:17 205:17 206:17 207:17 208:17 209:17 210:17 211:17 212:17 213:17 214:17 215:17
297:45 297:90 299:29 300:30 306:47 315:47 315:97 316:28 332:74 332:131 333:71 339:75 341:62 341:112 342:43 345:61
345:106 346:61 346:106 347:61 347:106 348:42 349:42 350:42 351:42 352:42 353:62 353:112 354:43 355:43 356:43
""".split()
)
# The listener generic changes three columns. The final port lookup
# also follows more setup code in the testable worker.
DELTAS = {
    "366:111": "366:114",
    "385:131": "385:134",
    "427:49": "447:49",
    "428:66": "448:69",
    "429:18": "449:18",
}


def records(img, path):
    _, entry, _, _, _, spans = calls(img, path)
    size = spans[entry]
    locations = locate(img, entry, size)
    labels = {f"{r}:{c}": (pc, slot) for r, c, pc, slot in locations}
    require(
        len(labels) == len(locations) == len({q for _, _, _, q in locations}),
        (img.tag, "duplicate site"),
    )
    return entry, size, labels


def raw_slots(img, row, column):
    # Check the readable, rebased Mach-O image for all matching file
    # pointers, even if no instruction materializes the address directly.
    needle = pack("<QII", len(FILENAME), row, column)
    slots = set()
    for lo, hi, _ in img.vm.mem_regions():
        span = 1 << 20
        for addr in range(lo, hi + 1, span):
            raw = bytes(img.vm.mem_read(addr, min(span + 24, hi + 1 - addr)))
            pos = 0
            while (pos := raw.find(needle, pos)) != -1:
                slot = addr + pos - 8
                pos += 1
                try:
                    (ptr,) = unpack("<Q", img.vm.mem_read(slot, 8))
                    if bytes(img.vm.mem_read(ptr, len(FILENAME))) == FILENAME:
                        slots.add(slot)
                except UcError:
                    continue
    return slots


def expected(tag, arch, early):
    if early:
        if (tag, arch) in (("m47", "arm64"), ("m48", "arm64")):
            return tuple(k for k in EARLY if k != "339:75")
        return EARLY
    return TARGET


def original(img):
    entry, size, labels = records(img, AND)
    early = isinstance(img, Image) and img.early
    require(
        tuple(labels) == expected(img.tag, img.arch, early),
        (img.tag, img.arch, tuple(labels)),
    )
    name = "339:75" if early else "392:75"

    def slot(label):
        if label not in labels:
            return "-"
        pc, q = labels[label]
        return f"{pc:#x}/{q:#x}"

    if img.arm and img.tag.startswith("m"):
        for k in [name] if early else [name, "367:53"]:
            slots = raw_slots(img, *map(int, k.split(":")))
            require(
                slots == ({labels[k][1]} if k in labels else set()), (img.tag, k, slots)
            )
    return (
        img.tag,
        img.arch,
        hex(entry),
        size,
        len(labels),
        " ".join(labels),
        slot(name),
        slot("367:53"),
    )


def history():
    rows = []
    for img in originals():
        rows.append(original(img))
        del img
        gc.collect()
    sizes = Counter(row[4] for row in rows)
    require(
        len({r[:2] for r in rows}) == len(rows) == 41
        and sizes == {50: 2, 51: 14, 66: 25},
        sizes,
    )
    print("slices", dict(sizes), "worker locations", sum(r[4] for r in rows))
    return "".join("\t".join(map(str, r)) + "\n" for r in [HEADER, *rows]).encode(
        "ascii"
    )


def compare(observed, strict):
    delta = {k: v for k, v in zip(TARGET, observed, strict=True) if k != v}
    require(not delta or not strict and delta == DELTAS, ("worker locations", delta))
    return len(TARGET) - len(delta), delta


def player(profile, path, strict):
    require(profile in PROFILES, "profile")
    img = local_image(path, owners=())
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    entry, _, labels = records(img, path)
    same, delta = compare(tuple(labels), strict)
    print(profile, hex(entry), f"{same}/{len(TARGET)} exact", delta)


def main():
    require(__debug__, "run without -O")
    cli = ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--player", nargs=2, metavar=("PROFILE", "LIBRARY"))
    cli.add_argument(
        "--strict",
        action="store_true",
        help="also require the listener and port positions",
    )
    a = cli.parse_args()
    if a.player:
        player(a.player[0], Path(a.player[1]), a.strict)
    elif a.strict:
        cli.error("--strict needs --player")
    elif a.write:
        TABLE.write_bytes(history())
    else:
        require(TABLE.read_bytes() == history(), "worker locations ledger")


if __name__ == "__main__":
    main()
