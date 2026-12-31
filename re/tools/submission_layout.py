"""Compare the Android submitter, Vec::retain and the remote report.

Only BL displacements and checked page/offset pairs for source locations may
differ. Keep all local branches and registers, and check shared call targets.
"""

from itertools import chain
from itch_reference import require
from naming_android import plt_imports
from opening_action_layout import symbols, projection, check_bindings
from opening_history import AND, Elf64
from pending_fire_history import loaded, REPORT, GAME_FILE
from submission_history import ASK, Request

RETAIN = "retain"
COUNTS = {ASK: (56, 8), RETAIN: (226, 12), REPORT: (59, 3)}
LOCS = {
    ASK: ((42, 655, 111),),
    RETAIN: ((179, 658, 60), (182, 658, 60), (186, 660, 38), (190, 660, 38)),
    REPORT: ((44, 677, 26),),
}


def android_code(path):
    original = path == AND
    img = loaded(path, original)
    r = Request(img)
    syms = symbols(path)
    elf = Elf64(path)
    for a, name in plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")]).items():
        syms[1][a].add(name)
    sizes = {
        x["value"]: x["size"] for x in elf.symtab() if x["type"] == 2 and x["size"]
    }
    roles = {ASK: r.entry, RETAIN: r.inner}
    if REPORT in img.names:
        [roles[REPORT]] = img.names[REPORT]
    spans = {k: (pc, sizes[pc]) for k, pc in roles.items()}
    parts = {k: projection((img, spans, None), syms, k, original) for k in spans}
    require(dict((i, d) for i, d, _ in parts[ASK][1])[20] == r.inner, "retain call")
    return parts


def location_table(role, delta):
    return [(i, GAME_FILE.decode(), line + delta, col) for i, line, col in LOCS[role]]


def compare_code(original, current, *, seven, outline, annotated=False, prior=False):
    want = {ASK, RETAIN, REPORT} if outline else {ASK, RETAIN}
    require(set(original) == set(COUNTS) and set(current) == want, "Android entry set")
    total = 0
    left = []
    right = []
    for role in COUNTS:
        words, targets, locations = original[role]
        require(
            (len(words), len(targets)) == COUNTS[role]
            and locations == location_table(role, 0),
            ("original projection", role),
        )
        if role not in current:
            continue
        code, calls, sites = current[role]
        if role == RETAIN and not seven:
            require(
                len(code) == 236 and len(calls) == 13 and code != words,
                "default retain is distinct",
            )
            continue
        require(code == words, ("changed instruction", role))
        if prior:
            rows = {655: (1226, 93), 658: (1228, 37), 660: (1233, 18), 677: (1213, 14)}
            expected = [
                (i, GAME_FILE.decode(), *rows[line]) for i, line, _ in LOCS[role]
            ]
        else:
            expected = location_table(role, 560 + int(annotated and role == REPORT))
        require(sites == expected, ("source rows", role))
        total += len(words)
        left.append(targets)
        right.append(calls)
    n = check_bindings(chain.from_iterable(left), chain.from_iterable(right))
    require(
        (total, n)
        == {
            (False, False): (56, 7),
            (False, True): (115, 9),
            (True, False): (282, 12),
            (True, True): (341, 12),
        }[(seven, outline)],
        "projection scope",
    )
    return total, n
