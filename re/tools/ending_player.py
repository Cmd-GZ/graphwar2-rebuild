"""Check set_state, including the no-limit path and deliberately different controls."""

from argparse import ArgumentParser
from pathlib import Path
from itertools import product
from ending_limit import all_sites, LIMITS
from ending_room import original, run, compare
from pending_fire_history import Report, loaded, verify, REPORT, detached
from itch_reference import require
from pending_state_history import (
    check_producer,
    check_platform,
    measure,
    variant_signature,
)
from opening_action_layout import symbols, projection, check_bindings
from pending_state_history import STATE, player
from opening_history import AND, Elf64
from naming_android import plt_imports


def projected(p, tag):
    im = player(p, p == AND)
    syms = symbols(p)
    elf = Elf64(p)
    for a, name in plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")]).items():
        syms[1][a].add(name)
    sizes = {
        r["value"]: r["size"] for r in elf.symtab() if r["type"] == 2 and r["size"]
    }
    [pc] = im.names[tag]
    return projection((im, {tag: (pc, sizes[pc])}, None), syms, tag, p == AND)


PROFILES = ("arm96", "arm99", "linux96", "win96")
EXTRA = ("controlled", "conditions", "case", "pair")
SIZE = {"baseline": 153, "pair": 162}
FILE = "src/graphwar_game_state_manager.rs"
LOCATIONS = {
    "original": ((256, 26), (230, 113), (223, 113), (231, 54), (224, 54)),
    "candidate": ((492, 26), (476, 113), (472, 113), (477, 50), (473, 50)),
    "baseline": ((516, 14), (499, 113), (495, 113), (500, 50), (496, 50)),
}


def libraries(profile, root):
    require(profile in PROFILES, "unknown profile")
    ext = ".dll" if profile == "win96" else ".so"
    names = ("baseline", "candidate") + (EXTRA if profile == "arm96" else ())
    result = {k: root / (k + ext) for k in names}
    require(all(p.is_file() for p in result.values()), "missing ending build")
    return result


def check_sites(kind, locs):
    gap = SIZE.get(kind, 163) - 163
    positions = [
        (112 + gap, FILE),
        (115 + gap, FILE),
        (118 + gap, FILE),
        (121 + gap, FILE),
        (125 + gap, FILE),
    ]
    require([(i, f) for i, f, _, _ in locs] == positions, "location site")
    observed = tuple((line, col) for _, _, line, col in locs)
    if kind in ("controlled", "candidate", "original", "baseline"):
        want = LOCATIONS["candidate" if kind == "controlled" else kind]
    else:
        want = ((522 if kind == "pair" else 520, 14), *LOCATIONS["baseline"][1:])
    require(observed == want, ("set_state locations", kind, observed))


def compare_code(reference, current, kind):
    words, calls, pins = reference
    ours, dests, locs = current
    require(len(words) == 163 and len(calls) == len(dests) == 18, "set_state calls")
    check_sites("original", pins)
    check_sites(kind, locs)
    require(kind in (*EXTRA, "baseline", "candidate"), "unknown control")
    require(len(ours) == SIZE.get(kind, 163), "set_state size")
    if kind in ("baseline", "case", "pair"):
        require(words != ours, "identical control")
        return None
    require(words == ours, "set_state body")
    require(check_bindings(calls, dests) == 11, "set_state destinations")
    return len(words)


def mode(kind):
    return {"baseline": "all", "pair": "equal"}.get(kind, "both")


def stores(profile, kind):
    if kind == "baseline" or not profile.startswith("arm"):
        return "0" * 16
    if kind == "case":
        return "0000111122220111"
    if kind == "pair":
        return "0000111111110000"
    return "0000000011110000"


def check_report(profile, kind, path, queue):
    r = Report(loaded(path))
    control = kind == "controlled"
    route = "report" if control else ("preload" if r.img.arm else "inline")
    sites, fail = verify(r, route, False, preload_drop=r.img.arm and not control)
    line = {"baseline": 1237, "case": 1241, "conditions": 1241, "pair": 1243}.get(
        kind, 1212
    )
    require(sites[12] == queue, "queue must match the state notification")
    require(fail[2:4] == (540, 23) and fail[-2:] == (line, 26), "report locations")
    require((REPORT in r.img.names) == (r.img.win or control), "separate report")
    if REPORT in r.img.names:
        [entry] = r.img.names[REPORT]
        detached(r, entry, False, sites, fail)
    if r.img.arm:
        [size] = {
            s["size"]
            for s in Elf64(path).symtab()
            if s["type"] == 2 and s["value"] == queue
        }
        require(size == (284 if profile == "arm96" else 268), "queue code size")
    return route


def check_library(profile, kind, path):
    check_producer(profile, path.read_bytes())
    img = player(path)
    check_platform(img, profile, path)
    sites, rows = all_sites(img, mode(kind))
    state, pcs = measure(player(path))
    require(
        sites[:5] == pcs[:5] and state == variant_signature(profile, "argument"),
        "phase change",
    )
    addresses = [rows[(a, b), x] for a, b, x in product(range(2), range(2), LIMITS)]
    # Label stores by the first test that reaches each instruction.
    seen = {}
    pattern = "".join(str(seen.setdefault(x, len(seen))) for x in addresses)
    require(pattern == stores(profile, kind), ("winner stores", pattern))
    route = check_report(profile, kind, path, sites[3])
    print(profile, kind, mode(kind), pattern, state[4], route, flush=True)


def validate(profile, root):
    variants = libraries(profile, root)
    for k, path in variants.items():
        check_library(profile, k, path)
    if profile == "arm96":
        code = projected(AND, STATE)
        for k, path in variants.items():
            same = compare_code(code, projected(path, STATE), k)
            print(
                profile, k, same or "different", "normalized instructions", flush=True
            )
    if not profile.startswith("arm"):
        print(
            "Only set_state tested. The supplied survival flags replace the manager call."
        )
        return
    reference = original()
    for k, path in variants.items():
        extra = compare(reference, run(path), mode(k))
        print(
            profile,
            k,
            len(reference),
            "client registries,",
            extra,
            "extra tag reads",
            flush=True,
        )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"), required=True)
    profile, folder = p.parse_args().players
    validate(profile, Path(folder))


if __name__ == "__main__":
    main()
