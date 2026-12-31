"""Recheck C-41 on two Android player pairs and exercise both weak lookups in one client."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import re
from subprocess import check_output

from itch_reference import require
from opening_player import AND, CASES, MAGIC, MUT, START, TABLE, Room, a, registry
from pending_boundaries import methods
from pending_fire_history import REPORT, Report, detached, fire, ids, loaded, verify
from pending_state_history import (
    HIGH,
    check_platform,
    check_producer,
    measure,
    original_signature,
    variant_signature,
)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE

GET = re.compile(r"GraphwarModuleContainer>?::get_module(?:$|::<)")


def combined(path, state, fired, order, old):
    """Use the real registry after opening a simultaneous-turn room. No lookup stubs."""
    syms, _ = methods(path or AND)
    m = Room(path)
    m.open_client()
    roles = {v: k for k, v in registry(m, path).items()}
    g, t = roles["GameStateManager"], roles["TurnManager"]
    parent = m.rq(m.modules)
    m.prepare(CASES["sim"], g)
    m.call(syms[START].start, (g,), max_steps=7_000_000)
    require(
        m.uc.reg_read(a.UC_ARM64_REG_PC) == MAGIC and m.remote == fired[0], "opening"
    )
    require(m.rq(g - 24) == 2 and m.rq(g - 8) == MUT, "synthetic caller")
    before = list(m.packets(syms["Event::serialize"].start))
    (row,) = [
        x.split("\t") for x in TABLE.read_text().splitlines() if x.startswith("sim\t")
    ]
    require(
        len(before) == int(row[3]) and sha256(b"\n".join(before)).hexdigest() == row[4],
        "opening wire",
    )

    def roster(values):
        require(m.rq(g + 88) == len(values), "roster length")
        require(m.rd(m.rq(g + 80), 4 * len(values)) == ids(values), "roster data")

    roster((59, 60, 58))
    events = []
    words = {}
    strong = set()

    def entered(u, pc, n, spec):
        key, receiver = spec
        require(u.reg_read(a.UC_ARM64_REG_X0) == receiver, (key, "receiver"))
        if key == "Q":
            require(
                m.rq(u.reg_read(a.UC_ARM64_REG_X1)) == HIGH + tag, "notification tag"
            )
        if key == "strong":
            strong.add(pc)
        events.append(key)

    def observe(u, op, p, n, v, key):
        require(n == 8, "counter width")
        if op != UC_MEM_WRITE:
            key = "read"
        elif key in ("registry", "loan", "game", "turn"):
            key += str(v & MUT)
        elif key == "game_borrow":
            key = "X" if v else "U"
        elif key == "turn_borrow":
            key = "B" if v else "R"
        events.append(key)
        if key in words:
            require(
                u.reg_read(a.UC_ARM64_REG_PC) == words[key], (key, "wrong instruction")
            )

    table = check_output(["nm", "-C", "--defined-only", path or AND], text=True)
    getters = {
        int(line.split()[0], 16) for line in table.splitlines() if GET.search(line)
    }
    require(
        len(getters) == 23 and len(roles) == 22,
        "strong query or registered manager census",
    )
    for pc, key, receiver in [
        (state[12], "lookup_turn", g + 224),
        (fired[3], "lookup_game", m.modules),
        (state[13], "soldiers", t),
        (state[3], "Q", m.queue + 24),
        (fired[7], "report", g),
        *((pc, "strong", parent + 24) for pc in getters),
    ]:
        if pc:
            m.uc.hook_add(UC_HOOK_CODE, entered, (key, receiver), begin=pc, end=pc)
    for p, key in [
        (parent, "registry"),
        (parent + 16, "loan"),
        (g - 24, "game"),
        (g - 8, "game_borrow"),
        (t - 24, "turn"),
        (t - 8, "turn_borrow"),
        (g + 72, "C"),
        (g + 80, "P"),
        (g + 88, "L"),
    ]:
        mask = UC_HOOK_MEM_WRITE | (UC_HOOK_MEM_READ if key == "L" else 0)
        m.uc.hook_add(mask, observe, key, begin=p, end=p + 7)
    m.uc.ctl_flush_tb()

    def lookup(owner):
        return (
            ["lookup_" + owner, "registry2", "loan1"]
            + ["strong"] * old
            + [owner + "2", "loan0", "registry1"]
        )

    tag = 30
    words = dict(
        zip(("C", "P", "L", "R", "turn1"), state[-5:], strict=True), B=state[10]
    )
    m.invoke(state[0], g, 4)
    require(
        events
        == ["Q"]
        + lookup("turn")
        + ["B", "soldiers"]
        + ["turn1" if k == "D" else k for k in order],
        ("sync", events),
    )
    roster((59, 60, 58))
    # Release the manually installed outer caller's borrow and reference.
    m.wq(g - 8, 0)
    m.wq(g - 24, 1)
    event = m.alloc(72)
    m.wr(event, fire(59) + bytes(60))
    events.clear()
    tag = 33
    words = dict(X=fired[5], read=fired[8], L=fired[9], U=fired[15], game1=fired[16])
    m.invoke(m.remote, event, m.client, m.modules)
    middle = ["X", "report", "read"] if fired[7] else ["read", "X"]
    require(
        events == lookup("game") + middle + ["L", "Q", "U", "game1"], ("fire", events)
    )
    require(len(strong) == 2 * old, ("strong entries", strong))
    roster((60, 58))
    packets = list(m.packets(syms["Event::serialize"].start))
    require(
        packets
        == before
        + [
            b'{"GameStateInfo":{"game_state":"SynchronizingResults"}}',
            b'{"FunctionFire":{"soldier_id":59}}',
        ],
        "event tail",
    )
    return len(strong)


def prediction(profile, role):
    """Freeze the independently measured combinations, including the mismatches."""
    if profile == "android":
        require(role == "reference", role)
        return original_signature("a60", "arm64"), "report", False
    require(profile in ("arm96", "arm96c", "arm99", "arm99b"), profile)
    if role == "listener":
        require(profile in ("arm96", "arm99"), profile)
        sig = variant_signature(profile, "argument")
        return (*sig[:4], "CPLRD", *sig[5:]), "preload", True
    require(role in ("baseline", "registry_only", "draw_only", "candidate"), role)
    sig = variant_signature(profile, "argument")
    if role in ("registry_only", "candidate"):
        sig = (*sig[:4], "CPLRD", *sig[5:])
    separate = profile.startswith("arm96") and role in ("draw_only", "candidate")
    return sig, "report" if separate else "preload", True


def recheck_repeat(primary, secondary, state, report, fields):
    """Recheck only the two measured paths when the build roots differ."""
    from pending_state_history import state_body

    require(primary.is_file() and secondary.is_file(), "missing repeat")
    require(not primary.samefile(secondary), "same build")
    primary_state = state_body(primary, state[0])
    sig, again = measure(loaded(secondary, False))
    require(
        again == state and sig == prediction(primary.parent.name, primary.stem)[0],
        "state sites changed",
    )
    require(primary_state == state_body(secondary, again[0]), "state bytes changed")
    again_report = Report(loaded(secondary, False))
    trace = again_report.run()
    require(trace == report and again_report.entry == fields[0], "initial dispatch")
    _, route, drop = prediction(primary.parent.name, primary.stem)
    more, _ = verify(again_report, route, False, preload_drop=drop)
    require(more == fields, "dispatch sites changed")
    print(
        "  second directory",
        len(primary_state),
        "bytes, all reached sites match",
        "file identical"
        if primary.read_bytes() == secondary.read_bytes()
        else "file differs",
    )


def probe(path, profile, role, repeat=None):
    original = path is None
    old = role in ("baseline", "draw_only")
    require(original == (profile == "android"), (path, profile))
    image = loaded(path or AND, original)
    if not original:
        check_producer(profile, path.read_bytes())
        check_platform(image, profile, path)
    sig, state = measure(loaded(path or AND, original))
    want, route, preload_drop = prediction(profile, role)
    require(sig == want and state[-5] == state[-4], ("state", sig, want))
    report = Report(image)
    observed = report.run()
    print(profile, (path or AND).name, sig[4], observed, flush=True)
    fields, fail = verify(report, route, False, preload_drop=preload_drop)
    require(fields[12] == state[3] and fields[3] != state[12], "queue or lookup target")
    named = image.names.get(REPORT, set())
    if route == "report":
        require(named == {fields[7]}, "named report target")
        detached(report, fields[7], False, fields, fail)
    else:
        require(not named and not fields[7], "unexpected standalone report")
    calls = combined(path, state, fields, sig[4], old)
    if repeat:
        recheck_repeat(path, repeat, state, observed, fields)
    print(
        "  nested strong",
        calls,
        "turn/game",
        *(hex(pc) for pc in (state[12], fields[3])),
        "writes/release",
        *(hex(pc) for pc in state[-5:]),
        "exclusive/report/length",
        hex(fields[5]),
        hex(fields[7]),
        hex(fields[8]),
        "push",
        hex(fields[12]),
        "named report",
        len(named),
        "conflicts",
        *fail[2:4],
        *fail[6:8],
    )


if __name__ == "__main__":
    require(__debug__, "run without -O")
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--players", required=True, type=Path)
    parser.add_argument(
        "--repeat",
        type=Path,
        help="separate builds of the usual two baseline/candidate pairs",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--cross",
        action="store_true",
        help="both Android toolchains, each NDK and each single-file change",
    )
    group.add_argument(
        "--previous",
        action="store_true",
        help="both halves predate the lookup and overview changes",
    )
    group.add_argument(
        "--bind-change",
        action="store_true",
        help="compare the two revisions in server_bind_build.sh",
    )
    args = parser.parse_args()
    if (args.previous or args.bind_change) and args.repeat:
        parser.error("use separate matched builds for the repeat check")
    profiles = ("arm96", "arm99") + (("arm96c", "arm99b") if args.cross else ())
    roles = ("baseline", "candidate") + (
        ("draw_only", "registry_only") if args.cross else ()
    )
    paths = {
        (profile, role): args.players / profile / (role + ".so")
        for profile in profiles
        for role in roles
    }
    require(
        len({sha256(p.read_bytes()).digest() for p in paths.values()}) == len(paths),
        "duplicate image",
    )
    probe(None, "android", "reference")
    for (platform, role), path in paths.items():
        repeat = None
        if (
            args.repeat
            and platform in ("arm96", "arm99")
            and role in ("candidate", "baseline")
        ):
            repeat = args.repeat / platform / path.name
            check_producer(platform, repeat.read_bytes())
            check_platform(loaded(repeat, False), platform, repeat)
        if args.bind_change:
            role = "candidate" if role == "baseline" else "listener"
        probe(path, platform, "baseline" if args.previous else role, repeat)
    print(
        "checked",
        len(paths),
        "players",
        "both previous" if args.previous else "matched roles",
    )
    if not args.cross:
        print("Crossed compiler/NDK and single-file controls NOT RUN")
