"""Compare constructor subscribe calls with the returned client, before any dispatch."""

import json
from struct import unpack

from linux_oracle import LinuxOracle, ROOT, _require as check

ROWS = [
    json.loads(row)
    for row in (ROOT / "fixtures/manager_constructor_truth.jsonl")
    .read_text()
    .splitlines()
]
RECORD = "FunctionHistoryRecorder"
ORDER = [r["name"] for r in ROWS]


class ClientSubscriptions:
    def __init__(self, vm, first_id=1, enabled=True):
        self.vm = vm
        self.rows = [r for r in ROWS if enabled or r["name"] != RECORD]
        self.next_id = first_id
        self.modules = []
        self.start = 0
        self.observed = []

    def subscribe(self, name, size, obj, vtable):
        group = self.rows[len(self.modules)]["subscriptions"]
        index = len(self.observed) - self.start
        check(index < len(group), "unexpected subscription")
        tag, expected = group[index]
        check(
            size == len(expected) and self.vm.rd(name, size) == expected.encode(),
            expected,
        )
        self.observed.append((self.next_id, tag, obj, self.vm.rq(vtable + 32)))
        self.next_id += 1
        return tag

    def add(self, name, owner):
        row = self.rows[len(self.modules)]
        check(row["name"] == name, ("module order", name))
        recent = self.observed[self.start :]
        check(len(recent) == len(row["subscriptions"]), ("subscriptions", name))
        check(
            all(self.vm.rq(obj) == owner for _, _, obj, _ in recent),
            ("module owner", name),
        )
        self.start = len(self.observed)
        self.modules.append(owner)

    def compare(self, entries, recorder):
        check(sorted(entries) == self.observed, "callback table")
        history = [
            (key, self.vm.rq(obj), fn) for key, tag, obj, fn in entries if tag == 35
        ]
        if recorder:
            check(
                len(history) == 1 and history[0][:2] == (63, recorder), "history owner"
            )
            return history[0][2]
        check(not history, "unexpected history callback")

    def verify(self, client, recorder, negative=False):
        m = self.vm
        check(len(self.modules) == len(self.rows) and self.start == len(self.observed))
        check(len(self.observed) == 68 + bool(recorder), "subscription count")
        buckets = LinuxOracle.buckets
        registry = m.rq(client + 64)
        check(
            sorted(self.modules)
            == sorted(m.rq(v + 16) for v in buckets(m, registry + 24, 32))
        )
        # The subscriber ID is u32. The next four bytes may contain uninitialized padding.
        entries = [
            (unpack("<I", m.rd(v, 4))[0], m.rq(b), m.rq(v + 8), m.rq(m.rq(v + 16) + 32))
            for b in buckets(m, client + 16, 56)
            for v in buckets(m, b + 8, 24)
        ]
        callback = self.compare(entries, recorder)
        if negative:
            # Corrupt copies of the observation, never the image or the running machine.
            (i,) = [i for i, row in enumerate(entries) if row[1] == 35]
            cases = [
                (entries[:i] + entries[i + 1 :], recorder, "callback table"),
                (entries, self.modules[19], "history owner"),
            ]
            for field in range(4):
                bad = entries.copy()
                bad[i] = tuple(v ^ int(k == field) for k, v in enumerate(bad[i]))
                cases.append((bad, recorder, "callback table"))
            for table, owner, error in cases:
                try:
                    self.compare(table, owner)
                except AssertionError as exc:
                    check(str(exc) == error, ("unexpected rejection", exc))
                else:
                    raise AssertionError("accepted invalid subscription")
            print("Rejected missing row, wrong owner and four changed callback fields")
        return callback
