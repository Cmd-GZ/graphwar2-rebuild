"""Verify the survival loop on standalone players and Android compiler controls."""

from argparse import ArgumentParser
from itertools import chain
from pathlib import Path

from ending_room import original, run, compare, execute, scenarios
from ending_limit import ALIVE
from ending_player import PROFILES, STATE, projected, compare_code as state_code
from pending_boundaries import methods
from struct import pack, unpack
from subprocess import check_output
from itch_reference import require
from opening_action_layout import check_bindings
from opening_history import AND
from pending_fire_history import Report, loaded, verify, REPORT, detached
from pending_state_history import (
    check_platform,
    check_producer,
    measure,
    variant_signature,
)
from submission_layout import android_code, location_table, COUNTS
from survival_history import Probe, load, check, PINS

EXTRA = (
    "seven",
    "both",
    "internal",
    "internal7",
    "only",
    "only7",
    "onlyboth",
    "tuple7",
    "old7",
)
OLD = ("baseline", "old7")
SEVEN = ("seven", "both", "internal7", "only7", "onlyboth", "tuple7", "old7")
PROMOTED = ("internal7", "only7", "onlyboth", "tuple7", "old7")
BOTH = ("both", "onlyboth")
BEFORE = ((1220, 98), (1221, 97), (1222, 24), (1225, 29), (1227, 43))
CANDIDATE = ((1220, 105), (1221, 105), (1222, 37), (1228, 46), (1229, 50))
TUPLE = (*CANDIDATE[:3], (1227, 46), (1228, 50))


def pins_for(kind):
    if kind in OLD:
        return BEFORE
    return TUPLE if kind == "tuple7" else CANDIDATE


def products(profile, root):
    require(profile in PROFILES, "profile")
    suffix = ".dll" if profile == "win96" else ".so"
    names = ("baseline", "candidate") + (EXTRA if profile == "arm96" else ())
    result = {k: root / (k + suffix) for k in names}
    require(all(p.is_file() for p in result.values()), "missing survival control")
    return result


def verify_player(profile, kind, path):
    check_producer(profile, path.read_bytes())
    img = load(path)
    check_platform(img, profile, path)
    probe = Probe(img)
    count = check(probe, pins_for(kind))
    require(
        (count["ids"], count["life"], count["team"]) == (100, 248, 142),
        "incomplete cases",
    )
    form = "data" if kind in PROMOTED else ("manager-x8" if img.arm else "manager")
    require(probe.kind == form, ("receiver", kind, probe.kind))
    sig, pcs = measure(loaded(path))
    require(sig == variant_signature(profile, "argument"), "state transition")
    report = Report(loaded(path))
    route = "report" if kind in BOTH else ("preload" if img.arm else "inline")
    sites, fail = verify(
        report, route, False, preload_drop=img.arm and kind not in SEVEN
    )
    require(
        sites[12] == pcs[3] and fail[2:4] == (540, 23) and fail[-2:] == (1212, 26),
        "report queue",
    )
    require(
        (REPORT in report.img.names) == (img.win or kind in BOTH), "separate report"
    )
    if REPORT in report.img.names:
        [entry] = report.img.names[REPORT]
        detached(report, entry, False, sites, fail)
    print(profile, kind, form, sig[4], route, flush=True)


def projection(path):
    return {
        **android_code(path),
        STATE: projected(path, STATE),
        ALIVE: projected(path, ALIVE),
    }


def compare_loop(original, candidate, kind):
    a, ac, al = original
    b, bc, bl = candidate
    require((len(a), len(ac), len(al)) == (170, 18, 5), "loop reference")
    require(
        sorted((line, col) for _, _, line, col in al) == list(PINS),
        "original locations",
    )
    require(
        sorted((line, col) for _, _, line, col in bl) == list(pins_for(kind)),
        "player locations",
    )
    require(
        [(i, f) for i, f, _, _ in al] == [(i, f) for i, f, _, _ in bl],
        "location operands",
    )
    different = [i for i, (u, v) in enumerate(zip(a, b, strict=True)) if u != v]
    if kind in OLD:
        require(len(different) == (51 if kind == "old7" else 54), "array control")
    else:
        require(
            different == ([] if kind in PROMOTED else [22, 23, 24, 25]),
            "argument preparation",
        )
        require(check_bindings(ac, bc) == 12, "survival calls")
    return len(a) - len(different)


def together(before, after, kind):
    # Check aliases across all five bodies, not just within one at a time.
    require(
        kind in BOTH and set(before) == set(after) == {*COUNTS, STATE, ALIVE},
        "complete group",
    )
    for key, expected in COUNTS.items():
        a, ac, al = before[key]
        b, bc, bl = after[key]
        require((len(a), len(ac)) == expected and a == b, "submission instructions")
        require(
            al == location_table(key, 0) and bl == location_table(key, 535),
            "submission locations",
        )

    def calls(d):
        return list(chain.from_iterable(d[k][1] for k in before))

    require(
        sum(len(x[0]) for x in before.values()) == 674 and len(calls(before)) == 59,
        "group coverage",
    )
    require(check_bindings(calls(before), calls(after)) == 24, "cross-method calls")


def serde_results(path, kind):
    """Run the derived implementation directly if the wrapper was inlined."""
    syms = methods(path)[0]
    require(("Event::serialize" in syms) == (kind == "only7"), "serialize wrapper")
    signature = "gw2_rebuild::graphwar_event::_::<impl serde::ser::Serialize for gw2_rebuild::graphwar_event::GraphwarEvent>::serialize"
    names = check_output(["nm", "-nSC", "--defined-only", path], text=True)
    matches = [
        int(x.split()[0], 16)
        for x in names.splitlines()
        if x.endswith(" t " + signature)
    ]
    require(len(matches) == 1, "unique serde event serializer")

    def encode(m):
        cap, base, head, count = unpack("<4Q", m.rd(m.queue + 24, 32))
        require(count == 1 and head < cap, "one queued outcome")
        origin = base + 72 * head
        ptr = m.alloc(8)
        dest = m.alloc(24)
        data = m.alloc(128)
        m.wq(ptr, dest)
        m.wr(dest, pack("<3Q", 128, data, 0))
        require(
            m.call(matches[0], (origin, ptr), max_steps=200000) == 0, "serde status"
        )
        capacity, out, n = unpack("<3Q", m.rd(dest, 24))
        require((capacity, out) == (128, data) and 0 < n <= 128, "derived output")
        return (bytes(m.rd(out, n)),)

    return tuple(execute(path, syms, s, encode=encode) for s in scenarios())


def validate(profile, root):
    builds = products(profile, root)
    for k, path in builds.items():
        verify_player(profile, k, path)
    if not profile.startswith("arm"):
        return
    if profile == "arm96":
        reference = projection(AND)
        for k, p in builds.items():
            current = (
                projection(p)
                if k in BOTH
                else {STATE: projected(p, STATE), ALIVE: projected(p, ALIVE)}
            )
            state_code(reference[STATE], current[STATE], "candidate")
            n = compare_loop(reference[ALIVE], current[ALIVE], k)
            if k in BOTH:
                together(reference, current, k)
            print(k, n, "matching loop instructions", flush=True)
    rooms = original()
    for k, p in builds.items():
        results = serde_results(p, k) if k == "only" else run(p)
        if k == "only7":
            require(results == serde_results(p, k), "wrapper and derived bytes")
        compare(rooms, results, "both")
        print(k, "matches 20 Android room traces", flush=True)


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"), required=True)
    profile, root = p.parse_args().players
    validate(profile, Path(root))


if __name__ == "__main__":
    main()
