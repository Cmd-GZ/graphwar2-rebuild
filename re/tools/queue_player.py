"""Compare the queue methods on players built by queue_build.sh."""

from argparse import ArgumentParser
from pathlib import Path
from ending_player import projected, PROFILES, check_bindings
from pending_state_history import check_producer, check_platform
from queue_publication import measure, addresses, named, ADD, SEND, AND
from itch_reference import require


def variants(profile, folder):
    require(profile in PROFILES, "unsupported compiler")
    names = (
        ("regular",) if profile == "arm99" else ("regular", "single", "byte", "byte1")
    )
    suffix = ".dll" if profile == "win96" else ".so"
    paths = {label: folder / (label + suffix) for label in names}
    require(all(p.is_file() for p in paths.values()), "missing queue player")
    return paths


def bodies(path):
    return [projected(path, key) for key in (ADD, SEND)]


def compare(ref, other, byte):
    # The bool control has one TBZ in place of CMP + B.NE. Check its bit,
    # register and destination before pairing the remaining instructions.
    first = []
    second = []
    for i, ((a, ac, al), (b, bc, bl)) in enumerate(zip(ref, other, strict=True)):
        require(not al and not bl, "unexpected locations")
        require((len(a), len(ac)) == [(69, 6), (65, 5)][i], "reference sizes")
        offset = 100 * i
        first.extend((offset + k, d, n) for k, d, n in ac)
        if not byte and i == 0:
            require(
                a[7] == 0x7100051F and a[8] & 0xFF00001F == 0x54000001,
                "compare w8 to one",
            )
            require(
                b[7] & 0xFFF8001F == 0x36000008 and b[7] & 0x7FFE0 == a[8] & 0xFFFFE0,
                "test low bit of w8",
            )
            require(a[:7] == b[:7] and a[9:] == b[8:], "prefix and suffix")
            offset += 1
        else:
            require(a == b, "queue instructions")
        second.extend((offset + k, d, n) for k, d, n in bc)
    require(len(first) == 11 and check_bindings(first, second) == 5, "queue calls")


def validate(profile, folder):
    ref = bodies(AND) if profile == "arm96" else None
    for label, path in variants(profile, folder).items():
        check_producer(profile, path.read_bytes())
        img = named(path)
        check_platform(img, profile, path)
        byte = label.startswith("byte")
        expected = "one" if byte else ("bit" if img.arm else "zero")
        measure(img, addresses(img), False, expected)
        if ref:
            actual = bodies(path)
            if label in ("byte1", "single"):
                compare(ref, actual, byte)
            else:
                require([len(k[0]) for k in actual] == [71, 64], "default sizes")
        print(
            profile,
            label,
            expected,
            "length-first, length-last, length-first",
            flush=True,
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"), required=True)
    profile, folder = cli.parse_args().players
    validate(profile, Path(folder))
