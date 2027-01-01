"""Compare C-46 v0 transport names in three Linux players and both Mac slices.

Direct markers, explicit arguments, closure suffixes and named entries are
separate observations. No inference about source declarations or inlining.
"""

import argparse
from collections import Counter
from pathlib import Path
from subprocess import check_output

import player_type_arguments as pa
import impl_groups as ig
import macos_symbols as ms
from itch_reference import require

SERVER = "GraphwarServerConnectionHandler"
FRAME = "GraphwarStreamBuffer"
PROCESS = (
    "server_broker_request_connection",
    "ServerBrokerRequestConnectionClient",
    "process",
    "",
)
CLIENT_NEW = "graphwar_game_client", "GraphwarGameClient", "new", ""
SERVER_NEW = "graphwar_game_server", "GraphwarGameServer", "new", ""
DATA = "graphwar_game_server", "GameServerData"
WORKER = "::graphwar_game_server::game_server_thread"
TYPED = {
    k: v
    for k, v in pa.observed_arguments().items()
    if k[1] in (pa.CLIENT, FRAME, DATA[1])
}


def targets(keys):
    focus = TYPED.keys() | {PROCESS} | {k for k in keys if k[1] == SERVER}
    require(focus <= keys, ("Mac transport paths missing", focus - keys))
    direct = Counter(k[1] for k in focus if not k[3])
    callbacks = Counter(k[1] for k in focus if k[3])
    require(direct == {pa.CLIENT: 7, FRAME: 2, PROCESS[1]: 1, SERVER: 7}, direct)
    require(callbacks == {pa.CLIENT: 3, DATA[1]: 1, SERVER: 6}, callbacks)
    return focus


def one(raw, key):
    hits = raw.get(key, ())
    require(len(hits) == 1 and hits[0][2] == 1, ("missing or aliased", key, hits))
    return hits[0][:2]


def retained(found, required):
    """All 24 historical discrepancies must stay distinct, including outside this change."""
    missing = set(required) - found.keys()
    require(not missing, ("historical key lost", missing))
    for key in required:
        hits = found[key]
        require(len(hits) == 1 and hits[0][3] == 1, ("historical key aliased", key))


def anchors(raw, crate):
    entries = {}
    for key in (CLIENT_NEW, SERVER_NEW, crate + WORKER):
        addr, name = one(raw, key)
        method = "game_server_thread" if isinstance(key, str) else "new"
        require(name.endswith(ig.field(method)), ("entry suffix", key, name))
        entries[key] = hex(addr)
    for key in ((*CLIENT_NEW[:2], "with_transport", ""), (*DATA, "assemble", "")):
        require(not raw.get(key), ("unexpected independent entry", key))
    return entries


def check_tail(key, raw, stage):
    """Suffixes are the observed spelling for these paths and these builds only."""
    field = ig.field(key[2])
    head, sep, tail = raw.rpartition(field)
    require(head and sep, ("method field", key, raw))
    if key[-1]:
        suffix = "0B6_"
        if key[:2] == DATA:
            suffix = "E0B9_" if stage == "baseline" else "0B8_"
        require(tail.endswith(suffix), ("closure tail", key, tail))
    elif stage == "baseline" and key[1] == FRAME:
        require(tail.endswith("9TcpStreamEB8_"), ("frame tail", key, tail))
    else:
        expected = ""
        if stage == "baseline" and key == PROCESS:
            expected = "B7_"
        elif (stage == "baseline" and key[1] == pa.CLIENT) or (
            stage in ("baseline", "client") and key[1] == SERVER
        ):
            expected = "B4_"
        require(tail == expected, ("direct tail", key, expected, tail))
        if expected and key[1] != pa.CLIENT:
            marker = "Ms3_" if key == PROCESS else "M"
            require(
                ig.mark(head + field, "gw2_rebuild", key[:3]) == marker,
                ("mark before instantiating crate", key, raw),
            )
    return tail


def inspect(table, stage, keys, focus, *, details=False):
    crate = "graphwarrust" if stage in ig.ARCHS else "gw2_rebuild"
    stats, explicit = pa.compare(keys, table.found)
    retained(table.found, pa.observed_arguments())
    print(stage, "shapes", stats)
    require(explicit == (TYPED if stage == "baseline" else {}), ("arguments", explicit))
    require(not any(shape == "ambiguous" for _, shape in stats), "ambiguous paths")
    print(stage, "named entries", anchors(table.raw, crate))
    strict = ig.methods(table.items, table.listing, crate)
    marks = {k: m for k, (m, _) in strict.items()}
    tails = Counter()
    for k in sorted(focus):
        addr, raw = one(table.raw, k)
        require(
            table.found[k] == [(*explicit.get(k, (None, None, False)), 1)],
            ("transport shape", k, table.found[k]),
        )
        tail = check_tail(k, raw, stage)
        if not k[-1]:
            eligible = stage != "baseline" and not (
                stage == "client" and k[1] == SERVER
            )
            marker = ("Ms_" if k == PROCESS else "M") if eligible else None
            require(marks.get(k[:3]) == marker, ("strict mark", k, marker, raw))
            tails[k[1], tail or "end"] += 1
        else:
            tails[k[1], "closure", tail[-3:]] += 1
        if details:
            mark = marks.get(k[:3]) if not k[-1] else "-"
            print(stage, k, hex(addr), explicit.get(k), mark, raw)
    print(stage, "transport tails", dict(tails))
    direct_marks = Counter(marks.get(k[:3]) for k in focus if not k[-1])
    print(stage, "transport strict", direct_marks)
    return marks


def reference(details):
    images = ms.images()
    keys = pa.plain_keys(images)
    focus = targets(keys)
    refs = []
    for arch in ig.ARCHS:
        listing = check_output(
            ["llvm-nm", "--defined-only", "-"], input=images[arch].data
        ).decode()
        table = pa.symbol_table(listing, "graphwarrust", macho=True)
        refs.append(inspect(table, arch, keys, focus, details=details))
    x, a = refs
    shared = x.keys() & a.keys()
    require(shared == {k[:3] for k in keys if not k[-1]}, "Mac direct key sets")
    require(all(x[k] == a[k] for k in shared), "Mac group mismatch")
    return keys, focus, {k: x[k] for k in shared}


def delta(keys, before, after):
    """Show disappearing names as well as newly eligible ones on their own axis."""
    old, old_marks = before
    new, new_marks = after
    lost = (keys & old.keys()) - new.keys()
    require(not lost, ("previously matched keys missing", lost))
    pa.changes(keys, old, new)
    for k in sorted((old.keys() ^ new.keys()) - keys):
        print("outside path", k, "entered" if k in new else "exited")
    for k in sorted(old_marks.keys() | new_marks.keys()):
        a, b = old_marks.get(k), new_marks.get(k)
        if a != b:
            scope = "shared" if (*k, "") in keys else "outside"
            print("strict", scope, k, a, "->", b)


def check_default(table, keys, focus, baseline_marks):
    """A default type hides type arguments but leaves the instance suffix."""
    anchors(table.raw, "gw2_rebuild")
    stats, explicit = pa.compare(keys, table.found)
    visible = {k: v for k, v in TYPED.items() if k[1] != pa.CLIENT}
    require(explicit == visible, ("default arguments", explicit))
    for key in sorted(focus):
        _, name = one(table.raw, key)
        check_tail(key, name, "baseline")
        require(
            table.found.get(key) == [(*visible.get(key, (None, None, False)), 1)],
            ("default shape", key),
        )
    marks = ig.methods(table.items, table.listing, "gw2_rebuild")
    require(
        {k: v[0] for k, v in marks.items()} == baseline_marks, "default impl groups"
    )
    print("default", stats, "strict groups unchanged")


def outlined_anchors(raw):
    """Check separately for the missing constructor and both outlined helpers."""
    require(not raw.get(CLIENT_NEW), "client constructor still present")
    worker_entry = "gw2_rebuild" + WORKER
    for key in (
        SERVER_NEW,
        worker_entry,
        (*CLIENT_NEW[:2], "with_transport", ""),
        (*DATA, "assemble", ""),
    ):
        _, name = one(raw, key)
        method = "game_server_thread" if isinstance(key, str) else key[2]
        require(name.endswith(ig.field(method)), ("outlined entry", key, name))


def worker_sites(path, outlined):
    import room_worker_sites as worker

    img = worker.local_image(path, owners=())
    entry, _, labels = worker.records(img, path)
    expected = [worker.DELTAS.get(k, k) for k in worker.TARGET]
    if outlined:
        expected = expected[20:]
    require(list(labels) == expected, ("worker location order", path, labels))
    print(path.name, "worker", hex(entry), "locations", len(labels))


def controls(directory, keys, focus, baseline_marks, paths):
    """Independently vary the default type argument and the two inlining hints."""
    default = directory / "default.so"
    unhinted = directory / "unhinted.so"
    check_default(pa.player_table(default, "linux96v0"), keys, focus, baseline_marks)
    table = pa.player_table(unhinted, "linux96v0")
    outlined_anchors(table.raw)
    stats, explicit = pa.compare(keys, table.found)
    require(not explicit, ("unhinted arguments", explicit))
    for key in sorted(focus):
        _, name = one(table.raw, key)
        check_tail(key, name, "candidate")
        require(
            table.found.get(key) == [(None, None, False, 1)], ("unhinted shape", key)
        )
    print("unhinted", stats, "constructor outlined")
    for path in (*paths, default, unhinted):
        worker_sites(path, path == unhinted)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--profile", choices=("linux96v0", "linux99"), required=True)
    stages = ("baseline", "client", "candidate")
    for stage in stages:
        cli.add_argument("--" + stage, required=True, type=Path)
    cli.add_argument("--details", action="store_true", help="include each raw v0 name")
    cli.add_argument(
        "--controls",
        type=Path,
        help="linux96v0 directory containing default.so and unhinted.so",
    )
    args = cli.parse_args()
    if args.controls and args.profile != "linux96v0":
        cli.error("--controls requires linux96v0")
    keys, focus, refs = reference(args.details)
    previous = None
    for stage in stages:
        table = pa.player_table(getattr(args, stage), args.profile)
        marks = inspect(table, stage, keys, focus, details=args.details)
        shared = refs.keys() & marks.keys()
        aligned = sum(refs[k] == marks[k] for k in shared)
        print(args.profile, stage, "strict matches", aligned, "/", len(shared))
        current = (table.found, marks)
        if previous:
            print("Changes to", stage, "(cause not inferred)")
            delta(keys, previous, current)
        previous = current
        if stage == "baseline":
            baseline_marks = marks
    if args.controls:
        paths = [getattr(args, stage) for stage in stages]
        controls(args.controls, keys, focus, baseline_marks, paths)


if __name__ == "__main__":
    main()
