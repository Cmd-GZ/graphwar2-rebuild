#!/usr/bin/env python3
"""Compare split and single-shot clears on level_8, using two Linux server images."""

import argparse
import gc
import json
import struct
from pathlib import Path

from campaign_late_input import (
    AX,
    DX,
    SI,
    FD,
    HUMAN,
    INFINITE,
    REPO_ROOT,
    SHA256,
    SITES,
    LinuxOracle,
    Pair,
    check,
    emu,
    frames,
    phase,
    turn,
    values,
)

ONE = "0.111*x"
TWO = "-0.02356*x*x-0.1416*x"
THREE = "-0.00056*x*x*x-0.01653*x*x+0.0038*x"
TARGETS = [93, 94, 95]
HITS = {"x/": [], ONE: [95], TWO: [93, 94], THREE: [95, 93, 94]}


def dead(m):
    alive = m.rq(m.managers[11] + 16) + 24
    bits = {m.u32(p): m.rd(p + 4, 1)[0] for p in LinuxOracle.buckets(m, alive, 8)}
    ticks = {m.u32(p): m.u32(p + 4) for p in LinuxOracle.buckets(m, alive + 48, 8)}
    check(set(ticks) <= set(TARGETS))
    check(all(bits[k] == int(k not in ticks) for k in TARGETS))
    return ticks


class ThreeTargets(Pair):
    def ref_trace(self, u, pc):
        # The shared late-input probe expects both teams alive throughout.
        if pc == 0x475A77:
            teams = [u.reg_read(reg) & 1 for reg in (AX, DX)]
            check(teams == [1, int(len(self.hits) != 3)])
        elif pc == 0x475C14:
            check((u.reg_read(AX) & 255) == self.winner)
        else:
            return super().ref_trace(u, pc)
        self.ref.append((SITES[pc], phase(self.r)))

    def revive(self, u, pc):
        self.writes.append(u.reg_read(SI) & 0xFFFF_FFFF)

    def step(self, now, *args, **kwargs):
        events = super().step(now, *args, **kwargs)
        if now and now > 2:
            check(dead(self.r) == dead(self.b))
            self.log.append((now, events))
        return events

    def play_two(self, fifth, sixth):
        curr = self.open()
        self.b.managers[11] = self.b.manager("life_manager")
        check(self.r.rd(self.r.gsm + 285, 1) == b"\1" and curr == {90: 91})
        check(not dead(self.r) and not dead(self.b))
        self.r.trace(0x475D2D, self.revive)
        self.winner = int(sixth != THREE)
        rows = []
        tick = 2
        for n, expr in enumerate(["x/"] * 4 + [fifth, sixth], 1):
            self.hits = HITS[expr]
            self.log, self.writes = [], []
            paths, details = self.submit(tick + 1, curr, {HUMAN: expr}, False)
            end = self.execute(tick + 2, paths, expr == "x/")
            events = [e for t, batch in self.log for e in batch]
            check(not values(events, "TurnCountInfo"))
            queued = [
                (q["entity_id"], q["tick"]) for q in values(events, "LifeQueuedDeath")
            ]
            deaths = [
                (d["entity_id"], t)
                for t, batch in self.log
                for d in values(batch, "LifeInfo")
            ]
            check(all(d["alive"] is False for d in values(events, "LifeInfo")))
            check(deaths == queued and [k for k, t in deaths] == self.hits)
            check(dead(self.r) == dict(deaths))
            check(self.r.u32(self.r.gsm + 280) == n - 1)
            final = n == 6
            order = [("end", 5), ("test", 5)] + (
                [("ending", 5), ("publish", 6), ("winner", 6)]
                if final
                else [("next", 5), ("wait", 5), ("state", 5)]
            )
            settled = self.step(end, expect=order)
            expected = [{"TurnCountInfo": {"turn_count": n}}]
            if not final:
                expected.extend(
                    {"LifeInfo": {"entity_id": k, "alive": True}} for k in TARGETS
                )
                expected += [
                    {"TurnInfo": {"player_id": HUMAN, "soldier_id": 91}},
                    {"EndOfTurnInfo": INFINITE},
                ]
            expected.append(
                {
                    "GameStateInfo": {
                        "game_state": "EndingGame" if final else "WaitingForFunctions"
                    }
                }
            )
            check([e for e in settled if "Tick" not in e] == expected, settled)
            check(frames(self.r.writes[FD]) == expected)
            check(self.writes == ([] if final else TARGETS))
            check(self.r.u32(self.r.gsm + 280) == n)
            check(dead(self.r) == (dict(deaths) if final else {}))
            check(phase(self.r) == (6 if final else 2))
            curr = turn(settled)
            if final:
                check(self.r.rd(self.r.gsm + 287, 1)[0] == self.winner)
            if n == 5:
                prefix = self.wire.hexdigest()
            self.grid()
            rows.append(
                dict(
                    count=n,
                    text=expr,
                    points=details[0][-1],
                    deaths=deaths,
                    end=end,
                    revived=self.writes,
                    dead_after=dead(self.r),
                )
            )
            tick = end
        return dict(
            level=8,
            turns=rows,
            winner=self.winner,
            prefix=prefix,
            wire=self.wire.hexdigest(),
            positions={
                i: struct.unpack("<2d", data) for i, data in self.positions.items()
            },
            **self.totals,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    check(__debug__)
    emu.SO = str(REPO_ROOT / ".reference/game/libgraphwarrust.so")
    print("Linux reference", SHA256)
    results = []
    for fifth, sixth in ((TWO, ONE), (ONE, TWO), (TWO, THREE)):
        p = ThreeTargets(args.player, 8)
        row = p.play_two(fifth, sixth)
        print("PASS", json.dumps(row, separators=(",", ":")), flush=True)
        results.append(row)
        del p
        gc.collect()
    check(results[0]["prefix"] == results[2]["prefix"])
    check(results[0]["turns"][:5] == results[2]["turns"][:5])
    print(
        "SUMMARY",
        {k: sum(r[k] for r in results) for k in ("steps", "events", "frames", "bytes")},
    )


if __name__ == "__main__":
    main()
