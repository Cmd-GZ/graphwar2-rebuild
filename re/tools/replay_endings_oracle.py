"""Check both winning flags and the result byte on projected replay endings.

Only dispatch table, roster and turn metadata updates and the final state.
The projection uses published LifeInfo, not the prediction queue or a clock.
See docs/06-verification.md §139 for scope and controls.
"""
import gc
from collections import Counter
import json
from pathlib import Path

from game_client_oracle import DX
from gen_test_expectations3 import SNAP_DEFAULT, load_replay, verify_corpus
from id_maker_oracle import StateOracle
from linux_oracle import ROOT, fixture_mode, jsonl

SNAP = Path(SNAP_DEFAULT)
TABLES = {'TeamInfo', 'RemoveTeam', 'LifeInfo', 'EntityRemoved',
          'TurnCountInfo', 'TurnLimitInfo', 'PlayerInfo', 'SoldierInfo', 'TargetInfo'}
END = {'GameStateInfo': {'game_state': 'EndingGame'}}


def survival(c):
    first = c.invoke(0x473520, c.gsm)
    return [first & 255, c.uc.reg_read(DX) & 255]


def measure(name, records, stop):
    c = StateOracle()
    c.step()
    assert survival(c) == [0, 0]
    for r in records[:stop + 1]:
        event = r['event']
        if event != END and not TABLES.intersection(event):
            continue
        text = json.dumps(event, separators=(',', ':')).encode()
        data, raw = c.alloc(len(text)), c.alloc(72)
        c.wr(data, text)
        c.invoke(0x5041b0, raw, data, len(text))
        assert c.wire(c.rd(raw, 72)) == event, (name, event)
        c.invoke(0x3e2830, raw, c.client, c.client + 64)
        c.invoke(0x3d3630, c.handler)
    assert c.rq(c.queue + 48) == c.rq(c.queue + 72) == 0
    assert c.rd(c.gsm + 288, 1)[0] == 6
    winner = c.rd(c.gsm + 287, 1)[0]
    flags = survival(c)
    team, life = c.managers[10:12]

    # Same shared maps and Rust byte getters as life_team_oracle.py.
    def table(manager, offset, read):
        ids = sorted(c.u32(p) for p in c.buckets(c.rq(manager + offset) + 24, 8))
        return [[i, c.invoke(read, manager, i) & 255] for i in ids]

    teams = table(team, 24, 0x3c2120)
    lives = table(life, 16, 0x454950)
    return dict(file=name, tick=records[stop]['tick'], count=c.u32(c.gsm + 280),
                limit=c.u32(c.gsm + 204) if c.u32(c.gsm + 200) else None,
                teams=teams, life=lives, flags=flags, winner=winner)


def rows():
    files, _ = verify_corpus(SNAP)
    for name in sorted(files):
        if name.isdecimal():
            records = load_replay(SNAP / name)
            for i, row in enumerate(records):
                if row['event'] == END:
                    yield measure(name, records, i)
                    gc.collect()


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    results = list(rows())
    print('flags, result byte:', Counter((tuple(r['flags']), r['winner']) for r in results))
    print('number of sides with entries:', Counter(len(set(dict(r['teams']).values())) for r in results))
    jsonl(ROOT / 'fixtures/replay_endings_truth.jsonl', results, write)
