"""Check the player call graph, including tail jumps and uncalled named initializers."""

from hashlib import sha256
from itertools import product
from subprocess import check_output

from desktop_history_vm import local_image
from itch_reference import require
from opening_history import ALIVE, GAME, INIT, NEXT, START, STATE, TURN, Elf64, PE, body
from pending_state_history import check_platform, check_producer

ROLES = {
    START: "open",
    ALIVE: "revive",
    STATE: "state",
    INIT: "initialize",
    NEXT: "advance",
    GAME + ("clear_functions",): "reset",
    TURN + ("initialize_players_turns",): "players",
    TURN + ("initialize_soldiers_turns",): "soldiers",
}
PROFILES = ("arm96", "arm99", "linux96", "win96")
VARIANTS = tuple(
    side + kind
    for side, kind in product(("baseline", "candidate"), ("", "-v0", "-outlined"))
)
EXTRA = ("split", "private", "restricted")


def expected(profile, variant):
    """Only the eight roles above are projected here. An edge can end in a tail jump."""
    require(
        profile in PROFILES
        and variant in VARIANTS + (EXTRA if profile == "arm96" else ()),
        "profile or variant",
    )
    advance = ("advance",)
    helpers = ("players", "soldiers")
    result = {}
    if variant == "private":
        middle = ("initialize",)
        result["initialize"] = advance
    elif variant == "restricted":
        middle = advance
    else:
        outline = variant.endswith("-outlined")
        old = variant.startswith("baseline")
        if outline or profile == "win96":
            result["initialize"] = helpers + (() if old else advance)
        if not outline:
            middle = helpers + advance
        elif old:
            middle = ("initialize", "advance")
        else:
            middle = ("reset", "initialize")
    return {"open": ("revive",) + middle + ("state",), **result}


def check_shape(profile, variant, graph, locations):
    require(
        graph == expected(profile, variant), ("opening calls", profile, variant, graph)
    )
    # The old local binding borrowed once for both calls. The split control
    # borrows twice. Both inline and outlined candidates have just one site.
    columns = [
        (line, col) for _, key, line, col in locations if key == "G" and col == 22
    ]
    if variant == "split":
        wanted = [(459, 22), (460, 22)]
    elif variant.startswith("baseline"):
        wanted = [(457, 22)]
    else:
        wanted = [(459, 22)]
    require(sorted(columns) == wanted, ("turn loan", profile, variant, columns))


def inspect(path, profile, variant):
    data = path.read_bytes()
    check_producer(profile, data)
    img = local_image(path, owners=(GAME, TURN))
    check_platform(img, profile, path)
    if img.win:
        pe = PE(path)
        sizes = {a + pe.image_base: b - a for a, b in pe.pdata_funcs()}
    else:
        sizes = {
            s["value"]: s["size"]
            for s in Elf64(path).symtab()
            if s["type"] == 2 and s["size"]
        }
    symbols = check_output(["nm", "--defined-only", path], text=True).splitlines()
    names = {}
    for k, r in ROLES.items():
        if k not in img.names:
            continue
        [pc] = img.names[k]
        require(pc not in names and sizes[pc] > 0, ("ambiguous entry", k))
        names[pc] = r
    [start] = img.names[START]
    raw = [
        s.split(None, 2)[2]
        for s in symbols
        if s.startswith(f"{start:016x} ")
        and s.split()[1] in ("T", "t")
        and not s.split()[2].startswith("$")
    ]
    require(len(raw) == 1, ("opening name", raw))
    v0 = (
        profile == "arm99"
        or variant.endswith(("-v0", "-outlined"))
        or variant == "split"
    )
    require(
        raw[0].startswith("_R" if v0 else "_ZN"),
        ("symbol style", profile, variant, raw),
    )
    child = variant not in ("private", "restricted")
    require(
        ("players" in names.values()) == child
        and ("soldiers" in names.values()) == child
        and ("reset" in names.values()) == (variant == "candidate-outlined"),
        "helper visibility",
    )
    graph = {}
    for pc, r in names.items():
        if r not in ("open", "initialize"):
            continue
        calls, sites = body(img, pc, sizes[pc], tail=True)
        graph[r] = tuple(names[p] for _, p in calls if p in names)
        if r == "open":
            locations = sites
    check_shape(profile, variant, graph, locations)
    print(
        sha256(data).hexdigest(),
        profile,
        variant,
        sizes[start],
        " ".join(f"{key}=" + ",".join(graph[key]) for key in sorted(graph)),
        flush=True,
    )


def products(folder, profile):
    require(profile in PROFILES, "profile")
    require(
        (folder / "source/Cargo.toml").is_file()
        and not (folder / "source/re").exists(),
        "standalone tree",
    )
    variants = VARIANTS + (EXTRA if profile == "arm96" else ())
    names = {
        k: folder / (k + (".dll" if profile == "win96" else ".so")) for k in variants
    }
    require(all(p.is_file() for p in names.values()), "missing opening product")
    return names
