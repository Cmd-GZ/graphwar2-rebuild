#!/usr/bin/env python3
"""Track one live room through six offline Linux/Windows 2.0.60 components.

No actual network. Use the real server, room provider, provider and request
handlers, broker client and lobby update. Cross VM boundaries with snapshots,
event frames and a copy of the broker map. The listener, time, directory loop
schedule, empty spare and Godot calls are modeled. Exclude the shutdown pump.
"""

import gc
import json
import struct

from pathlib import Path

from broker_events_oracle import Feed, frame as framed
from linux_oracle import fixture_mode, jsonl
from room_list_oracle import Rooms, label
from room_provider_oracle import Provider
from server_connection_oracle import V4, V6
from server_final_publication import PUBLISH, STORED, REMOVE
from server_loop_oracle import Thread, T, SI, HIGH, frame
from windows_broker_oracle import Broker, HANDLER, PORT, Peer, address
from windows_providers_oracle import Providers

OUT = Path(__file__).resolve().parents[1] / "fixtures/server_live_publication.jsonl"
REMOVE_TICK = 299
SAMPLES = (1, 2, 3, 297, 298, 299, 300, 301, 302)
LONG = (600, 601, 899, 900, 901, 1200, 1201, 1202, 1501)


def bodies(raw):
    messages = []
    while raw:
        n = int.from_bytes(raw[:2], "big")
        assert 0 < n <= len(raw) - 2
        messages.append(raw[2 : 2 + n].decode())
        raw = raw[n + 2 :]
    return messages


class Publish(Thread):
    def __init__(self, seed, remaining, players, after):
        self.seed = seed
        self.remaining = remaining
        self.initial = players
        self.after = after
        self.ticks = SAMPLES + LONG if after in ("keepalive", "silent") else SAMPLES
        self.events = []
        self.states = []
        self.infos = {}
        # Poll zero sets the room name and defaults before the first tick.
        setup = (0, ["name_Local 1", "reset_modes"], 0)
        ticks = [(t * T + 1, [], None) for t in range(1, self.ticks[-1] + 1)]
        now = ticks[-1][0]
        super().__init__([setup, *ticks, (now, ["stop"], now + 2)], 0, single=True)

    def start_thread(self):
        # Change only the first thread-local HashMap key, not the game seed.
        tls = self.hook_funcs[0x3E6260](None)
        assert (self.rq(tls), self.rq(tls + 8)) == (77, 78901)
        self.wq(tls, self.seed)
        for pc in (PUBLISH, STORED, REMOVE):
            self.trace(pc, self.record)
        super().start_thread()

    def values(self):
        return self.rq(self.managers[4] + 48), self.u32(self.rq(self.server + 96) + 80)

    def record(self, u, pc):
        t = len(self.steps) - 1
        if t < 0 or t > self.ticks[-1]:
            return
        actual, advertised = self.values()
        if pc == STORED:
            assert (
                self.events[-1][0:2] == [t, "publish"]
                and self.events[-1][-1] == actual == advertised
            )
        else:
            e = u.reg_read(SI)
            tag = self.rq(e) - HIGH
            entity = self.u32(e + 8) if tag == 14 else None
            self.events.append(
                [t, "publish" if pc == PUBLISH else "remove", tag, entity, actual]
            )

    def begin(self, u, pc):
        super().begin(u, pc)
        t = len(self.steps) - 1
        if t > self.ticks[-1]:
            return
        if t == 1 or (t == 301 and self.after == "join"):
            fd = 8 if t == 1 else 9
            self.accepted.append((fd, V4 if t == 1 else V6))
            self.bufs[fd] = frame(
                "NewConnectionRequest", major_version="2.0", minor_version="60"
            )
        elif t == 2:
            self.bufs[8] = frame("NewPlayerRequest", connection_id=89)
        elif t == 3 and self.initial == 2:
            self.bufs[8] = frame("NewBotRequest", connection_id=89, level=25)
        elif t == 4:
            players = sorted(
                self.u32(p) for p in self.buckets(self.managers[4] + 24, 8)
            )
            assert players == [90, 93][: self.initial]
            self.player = players[-1]
        elif REMOVE_TICK - 2 + self.remaining <= t <= REMOVE_TICK:
            self.bufs[8] = frame(
                "RemovePlayerRequest" if t == REMOVE_TICK else "RemoveSoldierRequest",
                player_id=self.player,
            )
        elif t == 301 and self.after == "axis":
            self.bufs[8] = frame("AxisModeChangeRequest")
        elif (
            t
            and t % 60 == 0
            and 8 not in self.closed
            and (t < REMOVE_TICK or self.after != "silent")
        ):
            self.bufs[8] = frame("TickRequest")

    def snapshot(self):
        super().snapshot()
        z = self.steps[-1]
        if not z["running"]:
            return
        t = len(self.steps) - 1
        assert z["counter"] == t and z["tick"] == bool(t)
        if t in self.ticks:
            info = self.rq(self.server + 96) + 24
            self.infos[t] = (self.name(info).encode(), self.rd(info + 24, 48))
        elif t:
            assert not z["dirty"]
        self.states.append(
            (*self.values(), z["dirty"], z["periodic"], self.rq(self.base + 32))
        )

    def serialize(self, t):
        # Serialize after execution, restoring the pointer into a private copy.
        name, tail = self.infos[t]
        q = self.alloc(72)
        assert name == b"Local 1"
        ptr = self.alloc(len(name))
        self.wr(ptr, name)
        self.wr(q, struct.pack("<3Q", len(name), ptr, len(name)) + tail)
        buf = self.alloc(32)
        data = self.alloc(4096)
        self.wr(buf, struct.pack("<4Q", 4096, data, 0, buf))
        assert not self.invoke_sparse(0x5060D0, q, buf + 24)
        assert self.rq(buf) == 4096 and self.rq(buf + 8) == data
        return json.loads(self.rd(data, self.rq(buf + 16)))

    def result(self):
        assert self.single and len(self.states) == self.ticks[-1] + 1
        assert [self.subscriptions[i][:2] for i in (45, 86)] == [
            (3, "entity_removed_event"),
            (20, "entity_removed_event"),
        ]
        if self.initial == 2:
            assert {
                "BotAdded": {"connection_id": 89, "player_id": self.player, "level": 25}
            } in self.steps[3]["stream"]
        soldiers = {
            v["soldier_id"]
            for e in self.steps[1 + self.initial]["stream"]
            if (v := e.get("SoldierInfo")) and v["player_id"] == self.player
        }
        assert len(soldiers) == 2

        def removed(t):
            return [
                e["EntityRemoved"]["entity_id"]
                for e in self.steps[t]["stream"]
                if "EntityRemoved" in e
            ]

        for t in (297, 298):
            for entity in removed(t):
                soldiers.remove(entity)
        ids = removed(REMOVE_TICK)
        assert (
            ids[0] == self.player
            and set(ids[1:]) == soldiers
            and len(soldiers) == len(ids) - 1 == self.remaining
        )
        pairs = [e[1:] for e in self.events if e[0] == REMOVE_TICK]
        order = [e[0] for e in pairs[:2]]
        assert sorted(order) == ["publish", "remove"]
        assert len(pairs) == 2 * len(ids)
        for i, who in enumerate(ids):
            for j, action in enumerate(order):
                before = i == 0 and (j == 0 or order[0] == "publish")
                assert pairs[i * 2 + j] == [
                    action,
                    14,
                    who,
                    self.initial - int(not before),
                ]
        stale = order[0] == "publish" and not soldiers
        final = self.initial - 1
        assert self.states[299] == (final, final + int(stale), True, 0, final)
        assert self.states[300] == (final, final + int(stale), False, 1 + final, final)
        if self.after in ("join", "axis"):
            assert self.states[301] == (final, final, True, 0, 1)
        else:
            end = 900 if self.after == "silent" else self.ticks[-1] + 1
            for t in range(300, end):
                assert self.states[t] == (
                    1,
                    1 + int(stale),
                    False,
                    2 if t % 300 == 0 else 0,
                    1,
                )
            if self.after == "silent":
                assert self.states[900] == (0, 0, True, 1, 0)
        replies = [
            v["TickReply"]["current_tick"]
            for s in bodies(self.writes[8])
            if "TickReply" in (v := json.loads(s))
        ]
        last = 299 if self.initial == 1 or self.after == "silent" else self.ticks[-1]
        assert replies == list(range(60, last + 1, 60))
        return dict(
            seed=self.seed,
            players=self.initial,
            remaining=self.remaining,
            after=self.after,
            target=self.player,
            callbacks=pairs,
            replies=replies,
            frames=relay(self),
        )


class Requests(Broker):
    def __init__(self):
        super().__init__()
        self.obj = self.initialize(HANDLER, 0x1ABF30, PORT)
        self.peers[82] = Peer(address(1082))
        self.accepts = [82]
        a = self.vm.alloc(48)
        self.vm.invoke(
            self.vm.method(HANDLER, "accept_connections", 0x1AB660), a, self.obj
        )
        assert not self.accepts and self.vm.rq(a + 16) == 1
        self.broadcast = self.vm.method(HANDLER, "send_event", 0x1AB650)

    def forward(self, frames):
        out = self.peers[82].output
        assert not out
        for body in frames:
            self.vm.invoke(self.broadcast, self.obj, self.deserialize(body))
        raw = bytes(out)
        out.clear()
        assert raw == b"".join(map(framed, frames))
        return raw


class DirectoryView(Rooms):
    """Copy live hash buckets and their address keys between two Linux VMs."""

    def source(self, kind, reader):
        if kind == "lan":
            assert reader is None
            return super().source(kind, None)
        table = reader.slot + 8
        base = self.lookup.broker
        self.wq(base, self.guard)
        old = reader.rq(table)
        size = reader.rq(table + 8) + 1
        assert 4 <= size <= 128
        control = self.alloc(size * 104 + size + 16) + size * 104
        self.wq(base + 8, control)
        self.wr(base + 16, reader.rd(table + 8, 40))
        self.wr(control, reader.rd(old, size + 16))
        for p in reader.buckets(table, 104):
            target = control + p - old
            q = p + 32
            n = reader.rq(q + 16)
            assert 0 < n < 32
            buf = self.alloc(n)
            self.wr(buf, reader.rd(reader.rq(q + 8), n))
            self.wr(target, reader.rd(p, 104))
            self.wr(target + 32, struct.pack("<3Q", n, buf, n))

    def labels(self, t, reader):
        obs = self.step(str(t), None, reader, True)
        names = {}
        counts = {}
        for find, write in zip(obs["steps"], obs["steps"][1:]):
            if find[0] == "find" and find[2] in ("RoomName", "PlayerCount"):
                assert write[0] == "text"
                dest = counts if find[2] == "PlayerCount" else names
                assert find[1] not in dest
                dest[find[1]] = write[1]
        assert names.keys() == counts.keys() and len(names) == len(obs["rows"])
        return {names[k]: counts[k] for k in sorted(names)}


def relay(r):
    provider = Provider()
    provider.construct(2, 1, "Local", 9876)
    assert provider.tick()["actions"] == [
        ["start", 9876],
        ["set_name", "Local 1"],
        ["reset_modes", "Local 1"],
    ]
    directory = Providers()
    directory.step(accept={70: "::ffff:192.0.2.1"})
    requests = Requests()
    reader = Feed()
    view = DirectoryView()
    reports = []
    prev = 0
    for t in r.ticks:
        actual, count, dirty, periodic, connections = r.states[t]
        fields = r.serialize(t)
        assert len(fields) == 9 and fields.pop("current_player_count") == count
        updates = [(0, count, True, fields)] if dirty else []
        # The spare is a modeled empty Setup room. Its first snapshot arrives
        # on the next pass after the provider requested a second room.
        if t == 3:
            updates.append((1, 0, True, {"address": "[::1]:9877"}))
        advance = (t - prev) * T
        prev = t
        out = provider.tick(*updates, advance=advance)
        assert out["status"] == "Ok" and not any(x[2] for x in out["rooms"])
        batch = directory.step(advance=advance, feed={70: out["wire"]})
        assert not batch["unread"]
        sent = bodies(bytes.fromhex(out["wire"]))
        updates = [
            s.replace("[::1]:", "192.0.2.1:")
            for s in sent
            if '"GameHeartbeat"' not in s
        ]
        assert batch["delta"] == updates
        forward = requests.forward(batch["delta"])
        assert not reader.bufs.get(37)
        reader.bufs[37] = forward
        seen = reader.tick(str(t))
        assert (
            seen["connected"]
            and not seen["unexpected"]
            and not seen["remaining"]
            and seen["drained"] == len(updates)
        )
        full = {
            json.loads(raw)["GameInfo"]["game_info"]["room_name"]: addr
            for _, addr, raw in batch["full"]
        }
        table = {
            label(reader.rd(key, 32)): reader.u32(key + 32 + 56)
            for key in reader.buckets(reader.slot + 8, 104)
        }
        labels = view.labels(t, reader)
        assert sorted(labels) == seen["rooms"] == sorted(full)
        assert len(full) == len(batch["full"]) == len(table)
        assert full["Local 1"] == "192.0.2.1:9876" and table[full["Local 1"]] == count
        assert labels == {name: f"  {table[addr]}  " for name, addr in full.items()}
        assert len(out["rooms"]) == 1 + int(count > 0)
        assert len(labels) == len(out["rooms"]) - int(t == 2)
        reports.append(
            dict(
                tick=t,
                actual=actual,
                advertised=count,
                updated=dirty,
                periodic=periodic,
                connections=connections,
                wire=sent,
                labels=labels,
            )
        )
    return reports


class TwoBots(Publish):
    """Remove two bots from the same room without changing its subscriptions."""

    def start_thread(self):
        self.ticks = tuple(sorted((*self.ticks, 5, 293, 294, 295, 296)))
        super().start_thread()

    def begin(self, u, pc):
        super().begin(u, pc)
        t = len(self.steps) - 1
        if t == 5:
            self.bufs[8] = frame("NewBotRequest", connection_id=89, level=25)
        if t == 6:
            assert sorted(
                self.u32(p) for p in self.buckets(self.managers[4] + 24, 8)
            ) == [90, 93, 96]
        if 293 + (2 - self.remaining) <= t <= 295:
            self.bufs[8] = frame(
                "RemovePlayerRequest" if t == 295 else "RemoveSoldierRequest",
                player_id=93,
            )
        if t == 296:
            self.player = 96

    def check_pair(self):
        frames = {f["tick"]: f for f in relay(self)}
        for t, who, actual, n in (
            (295, 93, 2, 2 - self.remaining),
            (299, 96, 1, self.remaining),
        ):
            events = [e for e in self.events if e[0] == t]
            assert len(events) == 2 * (n + 1) and events[0][2:4] == [14, who]
            order = ["remove", "publish"] if self.seed == 73 else ["publish", "remove"]
            assert [e[1] for e in events] == order * (n + 1)
            advertised = actual + int(self.seed == 74 and n == 0)
            for step in (t, t + 1):
                row = frames[step]
                assert (
                    row["actual"],
                    row["advertised"],
                    row["updated"],
                    row["connections"],
                ) == (actual, advertised, step == t, 1)
        assert frames[301]["advertised"] == 1


def cases():
    for seed in (73, 74):
        for players, after in (
            (1, "join"),
            (2, "axis"),
            (2, "keepalive"),
            (2, "silent"),
        ):
            for remaining in range(3 if after in ("join", "axis") else 1):
                yield Publish(seed, remaining, players, after).result()
                gc.collect()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    write = fixture_mode(__doc__)
    for seed in (73, 74):
        for remaining in (0, 2):
            TwoBots(seed, remaining, 2, "axis").check_pair()
            gc.collect()
    print("Two bots in one room: four removal order controls")
    rows = list(cases())
    assert len(rows) == 16 and sum(len(row["frames"]) for row in rows) == 180
    assert {(row["seed"], row["callbacks"][0][0]) for row in rows} == {
        (73, "remove"),
        (74, "publish"),
    }
    jsonl(OUT, rows, write)
