"""Compare the serialized Android roster and cosmetic events before and after dispatch."""

from argparse import ArgumentParser
from hashlib import sha256
from json import loads
from pathlib import Path
from unicorn import arm64_const as arm
from crossarch_emu import MAGIC
from guest_random import attach
from linux_oracle import LinuxOracle
from roster_room import (
    Room,
    AND,
    registry,
    methods,
    symbols,
    serialize_queue,
    serializer,
)
from history_recording_pair import arm_targets
from ending_room import deliver
from desktop_history_vm import HIGH
from itch_reference import require
from soldier_spawn_history import variants, string

EVENTS = Path(__file__).resolve().parents[1] / "fixtures/soldier_spawn_room.jsonl"


def setup(path, mode):
    m = Room(path)
    m.open_client()
    roles = {n: p for p, n in registry(m, path).items()}
    require(len(roles) == 22, "registry")
    g = roles["GameStateManager"]
    syms = methods(path or AND)[0]
    counter, table = symbols(path or AND)
    direct = serializer(syms, table, mode)
    [thread] = [pc for pc, v in table.items() if "rand::rngs::thread::thread_rng" in v]
    attach(m, thread, True, bytes(range(32)))
    [remote] = arm_targets(
        ((pc, n) for pc, v in table.items() for n in v),
        "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>",
    )
    deliver(m, 30, "GameStateInfo", dict(game_state="Setup"))
    m.invoke(m.pump, m.handler)
    m.wr(g + 284, b"\x01")

    for conn in (11, 22):
        m.invoke(syms["GameStateManager::request_new_player"].start, g, conn)
        m.invoke(m.pump, m.handler)
    require(m.u32(counter) == 72, "cursor")
    manager = roles["GraphicsManager"]
    soldiers = roles["SoldierManager"]
    effects = roles["EntityEffectManager"]

    request, text, stream = m.alloc(72), m.alloc(128), m.alloc(32)

    def send(conn):
        msg = b'{"AddSoldierRequest":{"player_id":%d}}' % (70 if conn == 11 else 71)
        m.wr(text, msg)
        m.decode_event(request, text, len(msg))
        require(m.rq(request) == HIGH + 16, "decode")
        m.invoke(remote, conn, request, stream, g + 216, g + 224)
        require(m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "request")

    def snapshot():
        info = []
        for i in range(3):
            info.append(
                {
                    m.u32(p): string(m.uc, p + 8)[1].decode()
                    for p in LinuxOracle.buckets(m, manager + 24 + 48 * i, 32)
                }
            )
        army = {
            m.u32(p): m.u32(p + 4) for p in LinuxOracle.buckets(m, soldiers + 24, 8)
        }
        effect = {
            m.u32(p): m.rd(p + 4, 1)[0] for p in LinuxOracle.buckets(m, effects + 24, 8)
        }
        return army, effect, info

    army = {}
    effect = {}
    clothes = [{}, {}, {}]
    out = []

    def verify():
        require(
            snapshot() == (army, effect, clothes),
            ("tables", snapshot(), army, effect, clothes),
        )
        require(m.u32(counter) == 72 + len(army) and not m.rq(m.queue + 72), "cursor")

    verify()
    for i, skin in enumerate((None, "bot_gold", "bot", "", "bot_", "some")):
        items = []
        if skin is not None:
            for j, (key, value) in enumerate(
                (("Skin", skin), ("Face", "face"), ("Hat", "hat"))
            ):
                kind = key + "GraphicsInfo"
                deliver(m, 51 + 2 * j, kind, dict(entity_id=70, graphics_str=value))
                m.invoke(m.pump, m.handler)
                clothes[j][70] = value
                items.append((kind, value))
                if j == 0 and skin.startswith("bot_"):
                    effect.update(dict.fromkeys(army, 3))
                verify()
        send(22)
        require(not serialize_queue(m, syms, direct), "nonleader")
        verify()
        send(11)
        raw = serialize_queue(m, syms, direct)
        expected = []
        if i < 5 or mode == "loose":
            soldier = 72 + i
            army[soldier] = 70
            ash = skin is not None and skin.startswith("bot_")
            effect[soldier] = 3 if ash else 1
            expected = [
                dict(SoldierInfo=dict(soldier_id=soldier, player_id=70)),
                dict(TeamInfo=dict(entity_id=soldier, team="Team1")),
            ]
            for j, (kind, value) in enumerate(items):
                clothes[j][soldier] = value
                expected.append({kind: dict(entity_id=soldier, graphics_str=value)})
            expected.append(
                dict(
                    EntityEffectInfo=dict(
                        entity_id=soldier,
                        effect_type="AshEffect" if ash else "DeathEffect",
                    )
                )
            )
        require(list(map(loads, raw)) == expected, (mode, i, "queue", raw, expected))
        out.extend(raw)
        verify()
        m.invoke(m.pump, m.handler)
        require(not m.rq(m.queue + 48), "drain")
        verify()
    return out


def verify(dump=False):
    ref = setup(None, "original")
    digest = sha256(b"\n".join(ref)).hexdigest()
    require(
        len(ref) == 27
        and digest
        == "792881714f69c99e9dea01959f54a63b28137fcce360426a860b87da22057ce3",
        "Android soldier events",
    )
    rows = b"\n".join(ref) + b"\n"
    if dump:
        print(rows.decode("ascii"), end="")
    else:
        require(EVENTS.read_bytes() == rows, "room fixture")
        print("original", len(ref), digest)
    return ref


def players(profile, root, ref):
    require(profile in ("arm96", "arm99"), "profile")
    for mode in variants(profile):
        got = setup(root / (mode + ".so"), mode)
        if mode == "loose":
            require(
                got[: len(ref)] == ref
                and len(got) == 33
                and sha256(b"\n".join(got)).hexdigest()
                == "e1e5aa80998a9e2bde8501683258a0f59b0beeec7e567cfee68646da40ab71f1",
                "sixth soldier",
            )
        else:
            require(got == ref, (profile, mode))
        print(profile, mode, len(got))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    opt = cli.parse_args()
    ref = verify(opt.dump)
    if opt.players:
        players(opt.players[0], Path(opt.players[1]), ref)
