"""Android 2.0.60. Run six owners through deserialization and the real room queue."""

import argparse
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from struct import pack, unpack
from functools import lru_cache

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    arm64_const as arm,
)

from soldier_count_history import sites
from soldier_table_history import REMOVE
from soldier_order_history import load, check_platform, check_producer
from opening_history import extents, body
from pending_fire_history import lookup
from queue_publication import disassembler

from roster_room import (
    Room,
    AND,
    registry,
    methods,
    symbols,
    serializer,
    serialize_queue,
)
from history_recording_pair import arm_targets
from ending_room import deliver
from desktop_history_vm import HIGH
from itch_reference import require
from module_container_oracle import ANDROID

OUT = Path(__file__).resolve().parents[1] / "fixtures/soldier_order_room.tsv"


@lru_cache(maxsize=4)
def addresses(path):
    file = path or AND
    img = load(file)
    sizes = extents(img, file)
    syms = methods(file)[0]
    counter, names = symbols(file)
    direct = serializer(syms, names, "original" if not path else "candidate")
    [remote] = arm_targets(
        ((pc, n) for pc, v in names.items() for n in v),
        "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>",
    )
    if path is None:
        require(
            sha256(AND.read_bytes()).hexdigest() == ANDROID
            and (remote, counter) == (0x3E3AD0, 0x8B4378),
            "original Android image",
        )
    _, inc, dec = sites(img)
    calls = body(img, inc, sizes[inc])[0]
    remove = body(img, dec, sizes[dec])[0]
    collect = remove[1][0] + 4
    code = list(disassembler(img).disasm(img.vm.mem_read(dec, sizes[dec]), dec))
    [last] = [
        op.address
        for op in code
        if collect < op.address < remove[2][0]
        and op.mnemonic == "ldur"
        and op.op_str.endswith("[x8, #-4]")
    ]
    callback = lookup(img, REMOVE)
    insert = calls[6][1]
    entry = {
        "add": inc,
        "insert": insert,
        "remove": dec,
        "collect": collect,
        "last": last,
        "push": syms["EventQueue::add_event"].start,
        "callback": callback,
    }
    require(entry["push"] == calls[7][1] == remove[3][1], "shared queue")
    if sizes[callback] == 96:
        entry["retain"] = body(img, callback, sizes[callback])[0][0][1]
    return syms, counter, direct, remote, entry, insert + sizes[insert]


KINDS = {8: "NewPlayerRequest", 16: "AddSoldierRequest", 17: "RemoveSoldierRequest"}
HOST = 11
ORIGINAL = (0x0EE9C49F7A55302E, 0x3611ECC7A27D5833)
FIXED = (11, 22)
CONTROL = (12, 22)
CASES = {
    ORIGINAL: [(2, 127), (11, 126), (28, 125)],
    FIXED: [(0, 127), (11, 125), (27, 126)],
    CONTROL: [(4, 126), (5, 127), (29, 125)],
}
PREFIX27 = "66c41d320a272c39ed1d0df5db7199246c8042f7fabd87ea1a2de2908acd1b92"


def compact(value):
    return dumps(value, separators=(",", ":"))


def run(keys, reset, path=None, *, guest=HOST + 5):
    syms, counter, direct, remote, entry, insert_end = addresses(path)
    # Leave the original thread RNG intact. Room supplies fixed syscall entropy.
    m = Room(path)
    m.open_client()
    roles = {k: p for p, k in registry(m, path).items()}
    require(len(roles) == 22, "registered modules")
    g = roles["GameStateManager"]
    s = roles["SoldierManager"] + 24
    players = roles["PlayerManager"] + 24
    effects = roles["EntityEffectManager"] + 24
    teams = m.rq(roles["TeamManager"] + 24) + 24

    def drain():
        m.invoke(m.pump, m.handler)
        require(
            not any(m.rq(p) for p in (g + 160, m.queue + 48, m.queue + 72)), "drain"
        )

    def rows():
        base = m.rq(s)
        items = [((base - p) // 8 - 1, m.u32(p), m.u32(p + 4)) for p in m.buckets(s, 8)]
        require(len(items) == m.rq(s + 24) == len({k for _, k, _ in items}), "soldiers")
        return items

    def pending():
        return [m.u32(m.rq(g + 152) + 4 * i) for i in range(m.rq(g + 160))]

    def state():
        return (
            rows(),
            {m.u32(p): m.u32(p + 4) for p in m.buckets(players, 8)},
            {m.u32(p): m.rd(p + 4, 1)[0] for p in m.buckets(teams, 8)},
            {m.u32(p): m.rd(p + 4, 1)[0] for p in m.buckets(effects, 8)},
        )

    def seeds():
        return unpack("<QQ", m.rd(s + 32, 16))

    deliver(m, 30, "GameStateInfo", {"game_state": "Setup"})
    drain()
    m.wr(g + 284, b"\1")  # The 22-module client registry stands in for the host.
    require(m.u32(counter) == 70 and seeds() == ORIGINAL, "guest initialization")
    require(state() == ([], {}, {}, {}), "unexpected roster")
    if reset:
        m.wr(counter, pack("<I", 82))
    if keys != ORIGINAL:
        m.wr(s + 32, pack("<QQ", *keys))
    require(seeds() == keys, "RandomState")
    sent = []
    emitted = []
    owners = {}
    army = {}
    sides = {}
    stage = ""
    trace = []
    control = []
    selected = []

    def enter(uc, pc, size, label):
        x = uc.reg_read(arm.UC_ARM64_REG_X0)
        y = uc.reg_read(arm.UC_ARM64_REG_X1)
        z = uc.reg_read(arm.UC_ARM64_REG_X2)
        lr = uc.reg_read(arm.UC_ARM64_REG_LR)
        if label == "insert":
            if x != s:
                return
            require((y, z) == (127, list(owners)[-1]), "insert arguments")
        elif label == "collect":
            sp = uc.reg_read(arm.UC_ARM64_REG_SP)
            ptr, n = m.rq(sp + 16), m.rq(sp + 24)
            require(n == 3, "owner result")
            selected.extend(m.u32(ptr + j * 4) for j in range(n))
        elif label == "last":
            ptr = uc.reg_read(arm.UC_ARM64_REG_X8)
            require(m.u32(ptr - 4) == selected[-1], "last ID")
        elif label == "push":
            require(x == m.queue + 24, "queue")
            label += f"({m.rq(y) - HIGH},{m.u32(y + 8)})"
        elif label == "callback":
            require(
                x == s - 24 and m.rq(y) == HIGH + 14 and m.u32(y + 8) == selected[-1],
                "subscriber",
            )
        elif label == "retain":
            if x != s:
                return
            require(m.u32(y) == selected[-1] and z == s - 16, "retain arguments")
        elif label in ("add", "remove"):
            require(x == g and y == list(owners)[-1], "request arguments")
        suffix = "" if label in ("collect", "last") else f"<-{lr - 4:x}"
        trace.append(f"{stage}/{label}{suffix}")

    def ctrl_access(uc, kind, addr, size, value, base):
        pc = uc.reg_read(arm.UC_ARM64_REG_PC)
        rw = "r" if kind == UC_MEM_READ else "w"
        if (stage == "add127" and entry["insert"] <= pc < insert_end) or (
            stage == "pump14" and rw == "w"
        ):
            control.append(f"{stage}/{pc:x}/{rw}{size}+{addr - base}")

    def request(tag, conn, owner=None, blocked=False):
        nonlocal stage
        payload = {"connection_id": conn} if tag == 8 else {"player_id": owner}
        msg = compact({KINDS[tag]: payload}).encode()
        addr, req, stream = m.alloc(len(msg)), m.alloc(72), m.alloc(32)
        m.wr(addr, msg)
        m.decode_event(req, addr, len(msg))
        require(
            m.rq(req) == HIGH + tag and m.u32(req + 8) == (conn if tag == 8 else owner),
            "decode",
        )
        sent.append(f"{conn}:".encode() + msg)
        before = state()
        start = m.u32(counter)
        require(not pending() and not m.rq(m.queue + 48), "entry")
        m.invoke(remote, conn, req, stream, g + 216, g + 224)
        raw = serialize_queue(m, syms, direct)
        emitted.extend(raw)
        require(not m.rq(m.queue + 72) and seeds() == keys, "secondary queue or keys")
        if blocked:
            require(
                not raw
                and not pending()
                and before == state()
                and m.u32(counter) == start,
                "nonleader",
            )
            drain()
            require(before == state(), "nonleader after pump")
            return
        packets = list(map(loads, raw))
        if tag == 17:
            last = [k for _, k, p in before[0] if p == owner][-1]
            require(
                before == state() and pending() == [last] and m.u32(counter) == start,
                "pending",
            )
            require(
                raw == (compact({"EntityRemoved": {"entity_id": last}}).encode(),),
                "14 bytes",
            )
            require(
                m.rq(m.rq(m.queue + 32) + 72 * m.rq(m.queue + 40)) == HIGH + 14,
                "14 discriminant",
            )
            if stage == "host":
                require(
                    selected == [k for _, k, p in before[0] if p == owner],
                    "collector order",
                )
                stage = "pump14"
            drain()
            require(
                rows() == [row for row in before[0] if row[1] != last],
                "ordered survivors",
            )
            del army[last]
            del sides[last]
        else:
            if tag == 8:
                owner = start
                owners[owner] = conn
                require(
                    packets[0]
                    == {"PlayerInfo": {"player_id": owner, "connection_id": conn}},
                    "player",
                )
                side = packets[1]["TeamInfo"]
                require(
                    side["entity_id"] == owner and side["team"] in ("Team1", "Team2"),
                    "new team",
                )
                sides[owner] = int(side["team"][-1]) - 1
                require(packets[2]["ColorInfo"]["entity_id"] == owner, "new color")
                packets = packets[3:]
            expected = []
            additions = range(start + 1, start + 3) if tag == 8 else (start,)
            for key in additions:
                army[key] = owner
                sides[key] = sides[owner]
                expected += [
                    {"SoldierInfo": {"soldier_id": key, "player_id": owner}},
                    {"TeamInfo": {"entity_id": key, "team": f"Team{sides[key] + 1}"}},
                    {
                        "EntityEffectInfo": {
                            "entity_id": key,
                            "effect_type": "DeathEffect",
                        }
                    },
                ]
            require(
                packets == expected and len([k for k in army if army[k] == owner]) <= 5,
                "spawn",
            )
            require(m.u32(counter) == max(additions) + 1 and not pending(), "increment")
            immediate = state()
            drain()
            require(state() == immediate, "spawn dispatch")
        items, got_players, got_teams, got_effects = state()
        require(
            {k: p for _, k, p in items} == army and got_players == owners, "owner map"
        )
        require(
            got_teams == sides and got_effects == dict.fromkeys(army, 1),
            ("team/effects", got_teams, got_effects),
        )
        require(seeds() == keys, "stable keys")
        return raw

    # A real NewPlayerRequest grants two soldiers. Let the leader remove both.
    # In the untouched counter variant, another pair uses the remaining 12 IDs.
    for conn in range(HOST, HOST + 6):
        pid = m.u32(counter)
        request(8, conn)
        for tag in [17, 17] if reset else [17, 17, 16, 16, 17, 17]:
            request(tag, HOST, pid)
        require(not rows(), "clean start")
    require(
        m.u32(counter) == 100
        and m.rq(s + 8) == 3
        and m.rd(m.rq(s), 12) == b"\xff" * 12,
        "empty table",
    )
    pids = list(owners)
    prefix = []
    for key in range(100, 128):
        require(m.u32(counter) == key, "contiguous IDs")
        if key == 127:
            stage = "add127"
            base = m.rq(s)
            require(m.rq(s + 8) == 31, "32 buckets before insertion")
            for label, pc in entry.items():
                m.uc.hook_add(UC_HOOK_CODE, enter, label, begin=pc, end=pc)
            m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                ctrl_access,
                base,
                begin=base,
                end=base + 39,
            )
            m.uc.ctl_flush_tb()
        request(16, HOST, pids[(key - 100) // 5])
        if key < 127:
            prefix.append([row[:2] for row in rows()])
    require(m.rq(s) == base and m.rq(s + 8) == 31, "no growth")
    require(
        list(army.values())
        == [p for p in pids[:-1] for _ in range(5)] + [pids[-1]] * 3,
        "5/5/5/5/5/3",
    )
    digest = sha256(compact(prefix).encode()).hexdigest()
    if keys == FIXED:
        require(digest == PREFIX27, "first 27 placements")
    stage = "guest"
    request(17, guest, pids[-1], blocked=True)
    require(
        not any(line.startswith("guest/") for line in trace),
        "unauthorized request entered manager",
    )
    stage = "host"
    before = [(b, k) for b, k, p in rows() if p == pids[-1]]
    [packet] = request(17, HOST, pids[-1])
    after = [(b, k) for b, k, p in rows() if p == pids[-1]]
    require(
        m.u32(counter) == 128 and len(rows()) == 27 and len(owners) == 6,
        "post dispatch",
    )
    require(before == CASES[keys], "last three")
    end = selected[-1]
    flow = [
        "add127/add",
        "add127/insert",
        "add127/push(15,127)",
        "add127/push(24,127)",
        "add127/push(56,127)",
        "host/remove",
        "host/collect",
        "host/last",
        f"host/push(14,{end})",
        f"pump14/push(25,{end})",
        "pump14/callback",
    ]
    if "retain" in entry:
        flow.append("pump14/retain")
    require([e.split("<-")[0] for e in trace] == flow, ("dispatch", trace))
    if keys == FIXED:
        require(
            [event.rsplit("/", 1)[1] for event in control]
            == ["r8+7", "r8+15", "r8+31", "r1+0", "w1+0", "w1+32", "w1+27", "w1+27"],
            "control probing",
        )
    require(after == before[:-1], "final two")
    require(
        len(sent) == (48 if reset else 72) and len(emitted) == (151 if reset else 199),
        "request counts",
    )
    return [
        "ctor" if keys == ORIGINAL else compact(keys),
        "82" if reset else "70",
        compact(pids),
        len(sent),
        len(emitted),
        digest,
        " ".join(control),
        compact(before),
        compact(selected),
        packet.decode(),
        compact(after),
        " ".join(trace),
        sha256(b"\n".join(sent)).hexdigest(),
        sha256(b"\n".join(emitted)).hexdigest(),
    ]


def series(path=None):
    rows = [run(keys, reset, path) for reset in (False, True) for keys in CASES]
    for i in range(3):
        require(rows[i][5:12] == rows[i + 3][5:12], "changed initial counter")
    for start in (0, 3):
        require(
            len({row[12] for row in rows[start : start + 3]}) == 1,
            "identical request bytes",
        )
    # Change only the rejected sender from the target's connection to a peer.
    peer = run(FIXED, False, path, guest=HOST + 4)
    [same_owner] = [r for r in rows if r[:2] == [compact(FIXED), "70"]]
    require(
        [i for i, (x, y) in enumerate(zip(same_owner, peer, strict=True)) if x != y]
        == [12],
        "only the request digest may change",
    )
    return rows


def encode(rows):
    columns = "keys cursor owners requests packets prefix27_sha256 ctrl_accesses before collected packet after calls requests_sha256 packets_sha256"
    return "".join(
        "\t".join(map(str, row)) + "\n" for row in [columns.split(), *rows]
    ).encode("ascii")


def normalized(row):
    parts = list(map(str, row))
    require(len(parts) == 14, "room fields")
    parts[6] = " ".join(
        a.split("/")[0] + "/" + a.rsplit("/", 1)[1] for a in parts[6].split()
    )
    # A separate retain call is not guaranteed. The erase is observed through
    # the control bytes and by reading back all surviving rows after dispatch.
    labels = [a.split("<-")[0] for a in parts[11].split()]
    if labels[-1:] == ["pump14/retain"]:
        labels.pop()
    parts[11] = " ".join(labels)
    return parts


def players(profile, folder):
    require(profile in ("arm96", "arm99"), "room architecture")
    reference = [
        r.split("\t") for r in OUT.read_text(encoding="ascii").splitlines()[1:]
    ]
    require(len(reference) == 6, "missing room samples")
    for mode in ("baseline", "candidate", "units", "both"):
        path = folder / (mode + ".so")
        check_producer(profile, path.read_bytes())
        check_platform(load(path), profile, path)
        for ref, row in zip(reference, series(path), strict=True):
            a, b = normalized(ref), normalized(row)
            require(
                a == b,
                (
                    profile,
                    mode,
                    row[:2],
                    [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y],
                ),
            )
        print(
            profile,
            mode,
            "six rooms plus peer control, 432 requests, 1249 primary queue packets",
            flush=True,
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    opt = cli.parse_args()
    if opt.players:
        players(opt.players[0], Path(opt.players[1]))
    elif opt.dump:
        print(encode(series()).decode("ascii"), end="")
    else:
        require(encode(series()) == OUT.read_bytes(), "soldier_order_room.tsv differs")
        print(
            "Android original, six rooms plus peer control, 432 requests, 1249 primary queue packets"
        )


if __name__ == "__main__":
    main()
