"""Compare five clean player builds with the pinned remote handler observations.

The baseline has colliding source coordinates, not corresponding event stops.
Only the candidate can use the full dispatch harness. Exercise the string
branches on both sides, independently of the panic paths.

With --clear-matrix all four builds already have separate callbacks. Require all
dispatch stops on every build and use the later Android publication paths.
"""

from argparse import ArgumentParser
import gc
from pathlib import Path
import re

from ban_list_history import reference
from desktop_history_vm import HANDLER, source_locations
from desktop_string_history import A, B, FIELDS, KEY, Dispatch, expected
from effect_replacement_history import PROFILES, machine
from itch_reference import require
from pending_fire_history import Report, loaded, verify
from pending_pair import probe as pending_arm
from pending_state_history import check_variant, measure, player
from remote_dispatch_vm import FILE, LEADER, REQUEST
from remote_handler_history import Later, check_initial, group, remaining, trace

LOG_LINES = {77, 129, 155, 175, 193, 216, 233, 326, 349, 372, 395, 417, 437, 465}
COLLISIONS = {(201, 27), (566, 22)}


def compare_stops(stops, rest, wanted):
    targets, extra = wanted
    require(
        stops.keys() == targets.keys(), ("event keys", stops.keys() ^ targets.keys())
    )
    for key, point in stops.items():
        require(point == targets[key], ("stop", key, point, targets[key]))
    require(rest == extra, ("other locations", rest, extra))


def compare_sites(sites, wanted, baseline):
    targets, extra = wanted
    want = set(targets.values()) | set(extra)
    require(len(want) == 171 and len(targets) == 170, "incomplete reference group")
    seen = set(sites)
    if baseline:
        require(
            len(seen) == 164 and seen & want == COLLISIONS,
            ("old location set", len(seen), seen & want),
        )
    else:
        require(seen == want, ("locations", seen ^ want))


def log_lines(data):
    lines = {int(n) for n in re.findall(re.escape(FILE) + rb":([0-9]+)", data)}
    require(lines == LOG_LINES, ("log locations", lines ^ LOG_LINES))


def dispatch(img, maps, wanted):
    names = {k for k in img.names if k[:2] == HANDLER[:2]}
    require(names == {HANDLER, REQUEST, LEADER}, ("named entries", img.producer, names))
    r = Later(img, maps)
    try:
        stops, gets, dests, direct = trace(r)
        require(not direct, ("request queue ABI", direct))
        check_initial(stops, r.sites, False)
        r.later(stops, gets, dests)
        rest = remaining(stops, r.sites, False)
        compare_stops(stops, rest, wanted)
        return len(stops)
    finally:
        r.close()


def check_string(img, baseline, when, busy, reads, passed):
    if baseline:
        # This control stops only on success. The old borrow locations differ.
        require(
            not busy and when in (None, "entry", "lookup", "lock"), "invalid control"
        )
        events = [0, "case", 8, 16, 24, 32, "get", "lock", "set"]
        value = (KEY ^ 1, B) if when == "entry" else (KEY, A)
    else:
        events, value = expected(img, when, busy)
        if img.arm:
            # Keep this mismatch with the original a requirement for this
            # candidate only. The historical oracle still requires ID first.
            require(events[2:5] == [32, 8, 16], "unexpected ARM reference")
            events[2:5] = [8, 32, 16]
    require(reads == events, (img.producer, when, "reads", reads, events))
    require(passed == value, (img.producer, when, "transfer", passed, value))


def strings(img, baseline):
    tests = [(t, False) for t in (None, "entry", "lookup", "lock")]
    if not baseline:
        tests.extend([("between", False), ("lookup", True)])
    d = Dispatch(img)
    try:
        setters = set()
        for tag in FIELDS:
            again = None
            for when, busy in tests:
                path, get, target, passed = d.run(tag, when, busy)
                check_string(
                    img, baseline, when, busy, [field for field, _ in path], passed
                )
                if again is None:
                    again = path, get, target
                    setters.add(target)
                if busy:
                    require(
                        get == again[1]
                        and target != again[2]
                        and path[:-1] == again[0][: len(path) - 1],
                        "borrow conflict",
                    )
                else:
                    require(again == (path, get, target), "changed setter path")
        require(len(setters) == len(FIELDS) == 4, "aliased setters")
        return len(FIELDS) * len(tests)
    finally:
        d.close()


def check(path, profile, baseline, maps, wanted):
    img = machine(path, profile)
    log_lines(path.read_bytes())
    sites = source_locations(img, {FILE: 0})[0]
    compare_sites(sites, wanted, baseline)
    stopped = "untraced" if baseline else dispatch(img, maps, wanted)
    cases = strings(img, baseline)
    order = "eager" if baseline else "capacity-first" if img.arm else "split"
    print(
        profile,
        path.name,
        "sites",
        len(sites),
        "stops",
        stopped,
        "diagnostic lines",
        len(LOG_LINES),
        "strings",
        order,
        cases,
    )


def pending(path, profile):
    """Check transition and fire independently. A named report body can be inlined here."""
    sig, pcs = measure(player(path))
    check_variant(profile, "argument", sig)
    require(pcs[-5] == pcs[-4], (profile, "roster pair"))
    img = loaded(path)
    route = "preload" if img.arm else "inline"
    verify(Report(img), route, False)
    print(profile, path.name, "pending", sig[4], route)


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--players", required=True, type=Path)
    ap.add_argument(
        "--clear-matrix",
        action="store_true",
        help="check all four variants in clear_event_build.sh",
    )
    args = ap.parse_args()
    require(__debug__, "assertions required")
    if args.clear_matrix:
        pending_arm(None, "android", "reference")
    wanted = group(False)
    maps, _ = reference()
    for profile in PROFILES:
        ext = ".dll" if profile == "win96" else ".so"
        roles = (
            ("baseline", "down", "up", "candidate")
            if args.clear_matrix
            else ("baseline", "candidate")
        )
        for label in roles:
            path = args.players / profile / (label + ext)
            check(
                path,
                profile,
                label == "baseline" and not args.clear_matrix,
                maps,
                wanted,
            )
            if args.clear_matrix and profile.startswith("arm"):
                pending_arm(path, profile, "listener")
            else:
                pending(path, profile)
            gc.collect()


if __name__ == "__main__":
    main()
