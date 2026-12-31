"""Compare ARM64 calls, Rust locations and words across the five setup requests."""

from argparse import ArgumentParser
from pathlib import Path
from roster_arm import captures, check_method, project
from itch_reference import require
from opening_action_layout import check_bindings
from setup_modes_history import AND, STEPS, methods, pins, variants

REF = (95, 92, 83, 96, 31)
SIZES = {
    "baseline": (93, 92, 83, 93, 31),
    "candidate": REF,
    "lookup": (96, 92, 83, 97, 31),
    "mut": (87, 85, 80, 88, 31),
    "same": (95, 92, 83, 96, 34),
    "after": (98, 92, 83, 96, 31),
    "unit7": REF,
    "only": REF,
    "grouped": (68, 65, 83, 69, 31),
}


def inlined(k, mode):
    sites = pins(k, mode)
    # The turn queue location belongs to the out-of-line setter.
    if k == "turn":
        sites = sites[:-1]
    return [(file.decode(), line, col) for file, line, col in sites]


def sizes(bodies):
    require(bodies.keys() == STEPS.keys(), "missing ARM entries")
    return tuple(len(bodies[k][2]) for k in STEPS)


def measure(original, player, variant):
    lengths = sizes(player)
    require(lengths == SIZES[variant], ("extent", variant, lengths))
    totals = [0] * 4
    matches = []
    orig_calls = []
    rebuilt_calls = []
    for k, a, b in zip(STEPS, REF, lengths, strict=True):
        if a != b:
            continue
        old = inlined(k, "original")
        new = inlined(k, variant)
        length, calls, locs, _, same, _ = check_method(original[k], player[k], old, new)
        matches.append(k)
        for source, sites, out in (
            (original, old, orig_calls),
            (player, new, rebuilt_calls),
        ):
            out.extend(
                ((k, i), dst, labels) for i, dst, labels in project(source[k], sites)[1]
            )
        totals = [
            x + y for x, y in zip(totals, (length, calls, locs, same), strict=True)
        ]
    n = check_bindings(orig_calls, rebuilt_calls)
    if lengths == REF:
        require(totals[:3] == [397, 43, 16], "full comparison")
    return lengths, matches, totals, n


def run(root):
    orig = captures(AND, methods)
    require(sizes(orig) == REF, "reference extents")
    require(set(variants("arm96")) == SIZES.keys(), "missing build control")
    for variant in variants("arm96"):
        player = captures(root / (variant + ".so"), methods)
        lengths, matches, totals, n = measure(orig, player, variant)
        print(
            variant,
            lengths,
            ",".join(matches),
            "words/bl/locations/raw",
            *totals,
            "targets",
            n,
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--arm96", type=Path, required=True)
    run(cli.parse_args().arm96)
