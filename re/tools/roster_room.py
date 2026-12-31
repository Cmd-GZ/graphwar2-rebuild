"""Run the roster cases on Android with all registered modules and real serializers.

Give the client registry the server flag, a scripted ID cursor and an isolated
ChaCha state. Stop before dispatching a player removal as in roster_requests.
"""

from argparse import ArgumentParser
from hashlib import sha256
from json import loads
from pathlib import Path
from struct import pack, unpack
from unicorn import UC_HOOK_MEM_WRITE, arm64_const as arm
from crossarch_emu import MAGIC
from desktop_history_vm import MASK
from guest_random import attach, cursor
from itch_reference import require
from linux_oracle import LinuxOracle
from opening_action_layout import symbols
from opening_player import AND, Room, registry, methods

FILE = Path(__file__).resolve().parents[1] / "fixtures/roster_requests_truth.jsonl"
NAMES = dict(
    join="request_new_player",
    change="request_change_team",
    remove="request_remove_player",
    soldier="add_soldier_to_player",
)
MANAGERS = "Player Team Color Soldier".split()


def encode_derived(m, address):
    # Invoke the guest's Serialize impl with an empty Vec writer.
    cap, base, head, count = unpack("<4Q", m.rd(m.queue + 24, 32))
    require(0 < count <= cap and head < cap, "invalid queue")
    writer = m.alloc(8)
    dest = m.alloc(24)
    data = m.alloc(512)
    for i in range(count):
        origin = base + 72 * ((head + i) % cap)
        m.wq(writer, dest)
        m.wr(dest, pack("<3Q", 512, data, 0))
        require(
            m.call(address, (origin, writer), max_steps=200000) == 0, "serde status"
        )
        capacity, out, n = unpack("<3Q", m.rd(dest, 24))
        require((capacity, out) == (512, data) and 0 < n <= 512, "serde output")
        yield bytes(m.rd(out, n))


def serialize_queue(m, syms, derived):
    packets = ()
    if m.rq(m.queue + 48):
        if "Event::serialize" in syms:
            packets = tuple(m.packets(syms["Event::serialize"].start))
        if derived is not None:
            direct = tuple(encode_derived(m, derived))
            if packets:
                require(direct == packets, "wrapper and derived bytes")
            packets = direct
    require(len(packets) == m.rq(m.queue + 48), "packet count")
    return packets


def serializer(syms, symbol_table, mode):
    require(("Event::serialize" in syms) == (mode != "only"), "event wrapper")
    derived = None
    if mode in ("only", "grouped"):
        sig = "gw2_rebuild::graphwar_event::_::<impl serde::ser::Serialize for gw2_rebuild::graphwar_event::GraphwarEvent>::serialize"
        [derived] = [pc for pc, names in symbol_table.items() if sig in names]
    return derived


def run_case(path, row, syms, thread, counter, derived):
    m = Room(path)
    m.open_client()
    roles = {key: p for p, key in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g = roles["GameStateManager"]
    m.wr(counter, pack("<I", row["seed"]))
    rng, core = attach(m, thread, True, bytes(range(32)))
    writes = []

    def mod(u, t, p, n, v, meta):
        require(n == 8, "counter width")
        writes.append((meta, v & MASK if v & MASK != MASK else -1))

    refs = {r[0]: roles[r + "Manager"] for r in MANAGERS}
    refs["Q"] = m.queue + 24
    for role, p in refs.items():
        for slot, op in [(p - 24, "r"), (p - 8, "b")]:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, mod, role + op, begin=slot, end=slot + 7)
    m.uc.ctl_flush_tb()
    result = []
    for index, step in enumerate(row["steps"]):
        op, arg = step["op"], step["arg"]
        m.wr(g + 284, bytes((1, 0, step["lock"], 3, step["phase"])))
        writes.clear()
        m.invoke(syms["GameStateManager::" + NAMES[op]].start, g, arg)
        actual = tuple(writes)
        require(m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "return")
        require(not m.rq(m.queue + 72) and not m.rq(m.queue + 16), "queue")
        require(
            all(
                m.rq(p - 24) == 1 and not m.rq(p - 8) for p in list(refs.values())[:-1]
            ),
            "release",
        )
        if op == "join":
            some = m.uc.reg_read(arm.UC_ARM64_REG_X0) & 0xFFFFFFFF
            value = m.uc.reg_read(arm.UC_ARM64_REG_X1) & 0xFFFFFFFF
            require(
                some == int(step["result"] is not None)
                and (not some or value == step["result"]),
                ("return ID", row["case"], index, some, value),
            )
        require(m.u32(counter) == step["cursor"], "cursor")
        removed = [m.u32(m.rq(g + 152) + 4 * j) for j in range(m.rq(g + 160))]
        require(removed == step["removed"], "removals")
        used = cursor(m, rng, core) if m.rq(core + 32) else 0
        packets = serialize_queue(m, syms, derived)
        want = step["events"]
        if op == "change" and len(want) > 2:
            order = [
                m.u32(p)
                for p in LinuxOracle.buckets(m, refs["S"] + 24, 8)
                if m.u32(p + 4) == arg
            ]
            teams = {e["TeamInfo"]["entity_id"]: e for e in want[2:]}
            require(
                len(teams) == len(order) == len(want) - 2
                and set(order) == teams.keys(),
                "soldier order",
            )
            want = want[:2] + [teams[i] for i in order]
        got = [loads(raw) for raw in packets]
        require(got == want, (row["case"], op, arg, got, want))
        result.append((op, packets, actual, used))
        if op != "remove":
            m.invoke(m.pump, m.handler)
            require(
                m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC and not m.rq(m.queue + 48),
                "dispatch",
            )
    return result


def trial(path=None, mode="original"):
    syms = methods(path or AND)[0]
    counter, symbol_table = symbols(path or AND)
    [thread] = [
        p
        for p, names in symbol_table.items()
        if "rand::rngs::thread::thread_rng" in names
    ]
    derived = serializer(syms, symbol_table, mode)
    return [
        x
        for line in FILE.read_text().splitlines()
        for x in run_case(path, loads(line), syms, thread, counter, derived)
    ]


PACKETS = "744b50296c5c8ed64139cc630a127606c0b48ed42ab48a4f07ccb833cb757eb6"
DIFF = {"read": 13, "single": 8, "short": 3}


def changed(mode, op, writes):
    writes = list(writes)
    if mode == "read" and op == "change" and writes:
        require(writes[1] == ("Tb", -1), "first team read")
        writes[1] = ("Tb", 1)
    if mode == "single" and op == "remove" and writes[1:3] == [("Pb", 1), ("Pb", 1)]:
        writes.pop(2)
    if mode == "short" and op == "change" and ("Sb", 1) in writes:
        writes.remove(("Sb", 0))
        writes.insert(writes.index(("Sb", 1)) + 1, ("Sb", 0))
    return tuple(writes)


def compare(ref, got, mode):
    diffs = 0
    for (op, packets, writes, used), row in zip(ref, got, strict=True):
        other = changed(mode, op, writes)
        require(row == (op, packets, other, used), ("roster", mode, op))
        diffs += int(other != writes)
    require(diffs == DIFF.get(mode, 0), ("control", mode, diffs))
    return diffs


def observe():
    records = trial()
    packets = [e for _, events, *_ in records for e in events]
    require(
        len(records) == 73
        and len(packets) == 128
        and sha256(b"".join(packets)).hexdigest() == PACKETS,
        "Android fixture",
    )
    return records


def run(profile, root, ref):
    variants = ["baseline", "candidate"]
    if profile == "arm96":
        variants += ["alias", "single", "read", "short", "only", "grouped", "unit7"]
    for mode in variants:
        got = trial(root / (mode + ".so"), mode)
        print(profile, mode, compare(ref, got, mode), "modified write sequences")
    if profile == "arm96":
        try:
            trial(root / "full.so")
        except ValueError as ex:
            require(
                ex.args[0] == ("return ID", "cap", 10, 1, 80),
                ("unexpected divergence", ex.args),
            )
        else:
            raise ValueError("eleventh player admitted undetected")
        print(profile, "full admitted ID 80 as the eleventh player")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "ROOT"))
    args = parser.parse_args()
    reference = observe()
    print("Android 2.0.60: 73 calls, 128 events", PACKETS)
    if args.players:
        require(args.players[0] in ("arm96", "arm99"), "profile")
        run(args.players[0], Path(args.players[1]), reference)
