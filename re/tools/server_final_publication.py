"""Observe the last room publication through the original Linux server.

Use the framed in-memory listener from the shutdown oracle. No extra subscriber
is installed. A different worker TLS seed allows both callback orders to run.
"""

import gc
from pathlib import Path
from server_shutdown_oracle import Shutdown, SI, HIGH, frame, fixture_mode, jsonl
from server_loop_oracle import T

OUT = Path(__file__).resolve().parents[1] / "fixtures/server_final_publication.jsonl"
PUMP, RETURN = 0x45279B, 0x4527A1
PUBLISH, STORED, REMOVE = 0x44E8F0, 0x44EC0D, 0x455250


class FinalPublication(Shutdown):
    def __init__(self, seed, removals):
        self.seed = seed
        self.removals = removals
        self.events = []
        self.pumping = False
        super().__init__((1,))

    def start_thread(self):
        # Keep the second hash key, gameplay RNG, ID source and clock model fixed.
        tls = self.hook_funcs[0x3E6260](None)
        assert (self.rq(tls), self.rq(tls + 8)) == (77, 78901)
        self.wq(tls, self.seed)
        due = 2 + self.removals
        now = due * T + 1
        self.counter = 300 - due
        self.samples = [(now, [], None)] * due + [(now, ["stop", "name_A"], now + 2)]
        for pc in (PUMP, RETURN, PUBLISH, STORED, REMOVE):
            self.trace(pc, self.observe)
        super().start_thread()

    def begin(self, uc, pc):
        super().begin(uc, pc)
        # Handshake and NewPlayerRequest are handled by Shutdown. Wait a full
        # dispatch between requests, otherwise both may choose the same soldier.
        if 3 <= len(self.steps) < len(self.samples):
            [player] = [self.u32(p) for p in self.buckets(self.managers[4] + 24, 8)]
            self.bufs[8] = frame("RemoveSoldierRequest", player_id=player)

    def observe(self, uc, pc):
        if pc == PUMP:
            self.pumping = True
        if not self.pumping:
            return
        count = self.rq(self.managers[4] + 48)
        advertised = self.u32(self.rq(self.server + 96) + 80)
        if pc == PUMP:
            assert (count, advertised) == (1, 1)
        elif pc == RETURN:
            assert count == 0 and self.rd(self.rq(self.server + 104) + 21, 1) == b"\x01"
            self.final_count = advertised
        elif pc == STORED:
            assert self.events[-1][0] == "publish"
            assert self.events[-1][2] == count == advertised
        else:
            event = uc.reg_read(SI)
            tag = self.rq(event) - HIGH
            assert tag == 14 or (tag == 29 and pc == PUBLISH)
            entity = self.u32(event + 8) if tag == 14 else None
            self.events.append(
                ["publish" if pc == PUBLISH else "remove", entity, count]
            )

    def result(self):
        base = self.row()
        [(player, connection)] = map(tuple, self.ids)
        assert (player, connection) == (90, 89)
        initial = self.steps[1]["stream"]
        assert {
            "PlayerInfo": {"player_id": player, "connection_id": connection}
        } in initial
        soldiers = {
            s["soldier_id"]
            for e in initial
            if (s := e.get("SoldierInfo")) and s["player_id"] == player
        }
        assert len(soldiers) == 2
        assert {
            e["TeamInfo"]["entity_id"] for e in initial if "TeamInfo" in e
        } == soldiers | {player}
        for step in self.steps[2:-1]:
            [soldier] = [
                e["EntityRemoved"]["entity_id"]
                for e in step["stream"]
                if "EntityRemoved" in e
            ]
            soldiers.remove(soldier)
        assert len(soldiers) == 2 - self.removals
        removed = [
            e["EntityRemoved"]["entity_id"]
            for e in base["events"]
            if "EntityRemoved" in e
        ]
        assert removed[0] == player and sorted(removed[1:]) == sorted(soldiers)
        assert self.events[0] == ["publish", None, 1]
        assert len(self.events) == 1 + 2 * len(removed)
        order = [k for k, _, _ in self.events[1:3]]
        assert sorted(order) == ["publish", "remove"]
        for i, entity in enumerate(removed):
            pair = self.events[1 + 2 * i : 3 + 2 * i]
            assert [(k, who) for k, who, _ in pair] == [(k, entity) for k in order]
            if i:
                assert all(n == 0 for _, _, n in pair)
        assert self.final_count == int(order[0] == "publish" and not soldiers)
        # Subscription ordinals for the player removal and room callbacks.
        assert [self.subscriptions[i][:2] for i in (45, 86)] == [
            (3, "entity_removed_event"),
            (20, "entity_removed_event"),
        ]
        return dict(
            seed=self.seed,
            remaining=len(soldiers),
            player=player,
            callbacks=self.events,
            advertised=self.final_count,
        )


def cases():
    for seed in (73, 74):
        for n in range(3):
            yield FinalPublication(seed, n).result()
            gc.collect()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    write = fixture_mode(__doc__)
    data = list(cases())
    assert {r["advertised"] for r in data} == {0, 1}
    jsonl(OUT, data, write)
