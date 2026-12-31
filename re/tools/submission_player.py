"""Check the independent players built by submission_build.sh."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from submission_dispatch import Dispatch, expected_locations, verify as dispatch_check
from submission_history import COUNTS, Request, verify as request_check
from submission_layout import android_code, compare_code
from submission_flow import original, run, compare_flow
from itch_reference import require
from opening_history import AND
from pending_fire_history import (
    Report,
    REPORT,
    loaded,
    verify as report_check,
    detached,
)
from pending_state_history import (
    check_platform,
    check_producer,
    measure,
    variant_signature,
)

PROFILES = ("arm96", "arm99", "linux96", "win96")
TYPES = ("baseline", "candidate", "copied", "early", "outline")
WITH_SEVEN = ("seven", "seven-outline", "both", "prior-controlled", "copied-controlled")
EXTRA = (*WITH_SEVEN, "threshold")
PRIOR = ("baseline", "prior-controlled")
SOURCES = {
    "baseline": ((1226, 93), (1228, 37), (1233, 18)),
    "candidate": ((1215, 111), (1218, 60), (1220, 38)),
    "early": ((1215, 111), (1218, 41), (1221, 38)),
}


def libraries(profile, root):
    require(profile in PROFILES, "unsupported build")
    variants = TYPES + (EXTRA if profile == "arm96" else ())
    ext = ".dll" if profile == "win96" else ".so"
    results = {k: root / (k + ext) for k in variants}
    require(all(p.is_file() for p in results.values()), "missing submission build")
    return results


def reads(profile, kind):
    if profile == "win96":
        return "cached" if kind == "early" else "notified"
    if kind in WITH_SEVEN:
        return "notified"
    return "lookup" if kind == "early" else "always"


def remote_positions(kind):
    if kind in PRIOR:
        return ((530, 17), (531, 22), (535, 17), (536, 22))
    return expected_locations(532)


def report_route(profile, kind):
    preload = profile.startswith("arm") and kind not in WITH_SEVEN
    if kind.endswith("outline") or (kind in EXTRA and kind != "seven"):
        return "report", preload
    return ("preload" if profile.startswith("arm") else "inline"), preload


def check_report(profile, kind, path, queue):
    r = Report(loaded(path))
    route, drop = report_route(profile, kind)
    sites, fail = report_check(r, route, False, preload_drop=drop)
    require(sites[12] == queue, "request and report use different add_event entries")
    require(fail[2:4] == remote_positions(kind)[-1], "report receiver")
    notice = (
        1213
        if kind in PRIOR
        else 1237 + int(kind == "early" or kind.endswith("outline"))
    )
    require(fail[-2:] == (notice, 14 if kind in PRIOR else 26), "report queue access")
    visible = route == "report" or profile == "win96"
    require((REPORT in r.img.names) == visible, "report symbol")
    if visible:
        [pc] = r.img.names[REPORT]
        detached(r, pc, False, sites, fail)
    return route, drop


def check_library(path, profile, kind):
    check_producer(profile, path.read_bytes())
    img = loaded(path)
    check_platform(img, profile, path)
    r = Request(img)
    mode = reads(profile, kind)
    locs = (
        SOURCES["baseline"]
        if kind in PRIOR
        else SOURCES.get(kind, SOURCES["candidate"])
    )
    _, tally = request_check(r, locs=locs, release=kind == "early", reads=mode)
    require(tally == COUNTS, "incomplete requests")
    dispatch_check(Dispatch(loaded(path)), remote_positions(kind))
    route, drop = check_report(profile, kind, path, r.queue)
    state, _ = measure(loaded(path))
    require(
        state == variant_signature(profile, "argument"),
        ("set_state", profile, kind, state),
    )
    print(
        profile,
        kind,
        mode,
        route,
        "early count" if drop else "late count",
        state[4],
        flush=True,
    )
    return tally


def validate(profile, root):
    products = libraries(profile, root)
    totals = Counter()
    for k, path in products.items():
        totals.update(check_library(path, profile, k))
    if profile == "arm96":
        code = android_code(AND)
        for kind in ("candidate", "copied", "outline", *EXTRA):
            size, n = compare_code(
                code,
                android_code(products[kind]),
                seven=kind in WITH_SEVEN,
                outline=report_route(profile, kind)[0] == "report",
                annotated=kind.endswith("outline"),
                prior=kind in PRIOR,
            )
            print(
                kind,
                size,
                "matching instruction words after relocation,",
                n,
                "bound targets",
            )
    print(profile, dict(totals), flush=True)
    if not profile.startswith("arm"):
        print("Desktop stops at the solver call. No full room.")
        return
    reference = original()
    for k, path in products.items():
        early = k == "early"
        changed = compare_flow(reference, run(path, early=early), early)
        require(changed == (14 if early else 0), "released loan count")
        print(
            profile,
            k,
            "48 steps, 161 serialized events, altered steps:",
            changed,
            flush=True,
        )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"), required=True)
    args = p.parse_args()
    profile, folder = args.players
    validate(profile, Path(folder))


if __name__ == "__main__":
    main()
