"""Check the opening side effects and their overlap with pending report controls.

The reduced desktop checks cover synchronization, set_state and the report
handler. Only the Android paths run the five complete room openings.
"""

from argparse import ArgumentParser
from dataclasses import replace
from itertools import chain
from pathlib import Path

from itch_reference import require
from opening_history import AND, FIXED, START, TURN_LOCATIONS
from opening_sync_history import PROFILES, variants, project
from opening_player import TABLE, lines, original
from pending_fire_history import Report, loaded, verify
from pending_state_history import (
    measure,
    check_platform,
    check_producer,
    variant_signature,
)
from rotation_layout import compare_calls, projection, sites, decoder
from rotation_player import run as rotations
from survival_player import ALIVE, STATE, projection as companions, check_bindings
from submission_layout import COUNTS, location_table
from survival_history import PINS

WITH_REPORT = ("both", "outer", "joint", "vis")
EXPANDED = ("outline", "outer7", "outer", "joint", "vis")
GAME = "src/graphwar_game_state_manager.rs"


def changed_id(ref):
    result = {}
    a = b'{"NewConnection":{"connection_id":70}}'
    b = b'{"ConnectionRemoved":{"connection_id":70,"reason":null}}'
    for k, r in ref.items():
        require(r.packets[:2] == (a, b), "reference synchronization")
        result[k] = replace(r, packets=(a, b.replace(b":70", b":71"), *r.packets[2:]))
    return result


def side_effects(path, profile, mode):
    check_producer(profile, path.read_bytes())
    img = loaded(path)
    check_platform(img, profile, path)
    arm = profile.startswith("arm")
    route = "report" if mode in WITH_REPORT else ("preload" if arm else "inline")
    fields, _ = verify(
        Report(img), route, False, preload_drop=route == "preload" and mode != "outer7"
    )
    sig, addr = measure(loaded(path))
    want = variant_signature(profile, "argument")
    if mode == "outline":
        want = (*want[:4], "CPLRD", *want[5:])
    require(sig == want, ("set_state", mode, sig))
    if mode in WITH_REPORT:
        require(fields[12] == addr[3], "report and state queue")
    print(profile, mode, route, sig[4], flush=True)


def source_refs(refs, current):
    require(set(refs) == set(current), "source operands")
    turn = []
    game = []
    for i, (path, line, col) in refs.items():
        if path == "src/graphwar_turn_manager.rs":
            turn.append((line, col))
            dest = (line + 225, col)
        else:
            require(path == GAME, "opening module")
            game.append((line, col))
            dest = project("candidate")[FIXED[START].index((line, col))]
        require(current[i] == (path, *dest), ("source reference", i, current[i]))
    require(
        sorted(turn) == TURN_LOCATIONS and sorted(game) == FIXED[START],
        "opening locations",
    )


def raw(path):
    img, sizes = sites(path, path == AND)
    [p] = img.names[START]
    return list(decoder(img).disasm(img.vm.mem_read(p, sizes[p]), p))


def opening_code(original, after, raw_a, raw_b, kind):
    a, calls, refs = original
    b, targets, new = after
    source_refs(refs, new)
    require(len(calls) == 109 and compare_calls(calls, targets) == 38, "opening calls")
    differences = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    same = sum(x.bytes == y.bytes for x, y in zip(raw_a, raw_b, strict=True))
    require(len(a) == len(raw_a) == 999, "opening span")
    expected = [8, 9, 10]
    if kind == "outline":
        expected.extend((528, 529))
        for words, reg in ((raw_a, "x11"), (raw_b, "x8")):
            require(
                [(op.mnemonic, op.op_str) for op in words[528:530]]
                == [("fmov", f"{reg}, d0"), ("and", f"x8, {reg}, #0x8080808080808080")],
                "mask register",
            )
    require(
        differences == expected and same == (821 if kind == "outline" else 823),
        ("opening code", kind, same, differences[:9]),
    )
    print(kind, same, "raw opening words, remaining indices", differences, flush=True)


def shared(branches, others):
    pairs = {}
    for a, b in chain(branches, others):
        require(pairs.setdefault(a, b) == b, "split call target")
    require(
        len(pairs) == len(set(pairs.values())) == 47, "merged or missing call target"
    )


def together(left, right, calls, targets, mode):
    require(
        set(left) == set(right) == {*COUNTS, STATE, ALIVE}, "five companion methods"
    )
    for k, (words, branches, locs) in left.items():
        code, _, pins = right[k]
        if k in COUNTS:
            require(
                (len(words), len(branches)) == COUNTS[k]
                and locs == location_table(k, 0)
                and pins == location_table(k, 404),
                "submitter source",
            )
        else:
            require(
                (len(words), len(branches)) == ((163, 18) if k == STATE else (170, 18)),
                "companion size",
            )
            if k == STATE:
                old = [
                    (112, 256, 26),
                    (115, 230, 113),
                    (118, 223, 113),
                    (121, 231, 54),
                    (125, 224, 54),
                ]
                new = [
                    (112, 375, 26),
                    (115, 359, 113),
                    (118, 355, 113),
                    (121, 360, 50),
                    (125, 356, 50),
                ]
            else:
                old = [
                    (107, 875, 46),
                    (111, 876, 50),
                    (115, 867, 105),
                    (118, 868, 105),
                    (122, 869, 64),
                ]
                require(
                    sorted((line, c) for _, line, c in old) == list(PINS),
                    "team locations",
                )
                new = [(i, line + 269, 37 if line == 869 else c) for i, line, c in old]
            for observed, expected in ((locs, old), (pins, new)):
                require(
                    observed == [(i, GAME, line, c) for i, line, c in expected],
                    "companion source",
                )
        diff = [i for i, (x, y) in enumerate(zip(words, code, strict=True)) if x != y]
        require(
            diff == ([22, 23, 24, 25] if mode == "outer" and k == ALIVE else []),
            ("companion code", k, diff[:10]),
        )

    def edges(group):
        return list(chain.from_iterable(group[k][1] for k in left))

    a, b = edges(left), edges(right)
    require(len(a) == 59 and check_bindings(a, b) == 24, "companion calls")
    shared(
        ((calls[i][0], targets[i][0]) for i in calls),
        ((x[1], y[1]) for x, y in zip(a, b, strict=True)),
    )
    print(mode, "six bodies, 168 calls to 47 targets", flush=True)


def players(profile, folder):
    require(profile in PROFILES, "profile")
    ext = ".dll" if profile == "win96" else ".so"
    paths = {k: folder / (k + ext) for k in variants(profile)}
    require(all(p.is_file() for p in paths.values()), "missing build")
    for name, p in paths.items():
        side_effects(p, profile, name)
    if not profile.startswith("arm"):
        print("Desktop side effects only. No full opening.")
        return
    ref = original()
    require(lines(ref) == TABLE.read_text(encoding="ascii"), "opening sequence")
    changed = changed_id(ref)
    expected = rotations(None, "original", ref)
    for name, p in paths.items():
        result = rotations(
            p,
            "outline" if name in EXPANDED else "candidate",
            changed if name == "twice" else ref,
        )
        require(result == expected, ("turn rotation", name))
    if profile == "arm96":
        before = projection(AND)
        raw_a = raw(AND)
        others = companions(AND)
        for name in ("outline", "outer7", "outer", "joint"):
            path = paths[name]
            after = projection(path)
            opening_code(before, after, raw_a, raw(path), name)
            if name in ("outer", "joint"):
                together(others, companions(path), before[1], after[1], name)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument(
        "--players", nargs=2, required=True, metavar=("PROFILE", "DIRECTORY")
    )
    profile, folder = cli.parse_args().players
    players(profile, Path(folder))
