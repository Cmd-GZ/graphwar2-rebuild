"""Check the real registry calls inside C-39/C-40 without substituting a lookup."""

import argparse
import re
import subprocess
from collections import Counter
from hashlib import sha256
from pathlib import Path

from effect_ingress import Trace, expected_trace
from module_container_oracle import targets
from module_registry_history import check_symbols
from pending_state_history import check_producer
from name_rank_dispatch import Room
from string_info_unwind import Compare, INDEX
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

TAG = re.compile(r"GraphwarModuleContainer>?::get_module(_wk)?(?:$|::<)")


def entrances(path, arm):
    if path:
        pairs = {}
        for line in subprocess.check_output(
            ["nm", "-Cn", "--defined-only", path], text=True
        ).splitlines():
            hit = TAG.search(line)
            if hit:
                pairs[int(line.split()[0], 16)] = "W" if hit[1] else "S"
    else:
        pairs = {
            pc: k
            for _, _, _, get, wk in targets("arm64" if arm else "x86")
            for pc, k in ((get, "S"), (wk, "W"))
            if pc
        }
    assert Counter(pairs.values()) == {"W": 20, "S": 23}
    return pairs


def watch(t, path, arm):
    calls = Counter()
    seen = {}

    def hook(u, pc, n, kind):
        if not t.active:
            return
        vm = t.m
        handle = vm.client + 64
        registry = vm.rq(handle)
        assert vm.rq(registry + 48) == 22
        assert u.reg_read(t.args[0]) == (handle if kind == "W" else registry + 24)
        assert (vm.rq(registry), vm.rq(registry + 16)) == (
            (1, 0) if kind == "W" else (2, 1)
        )
        t.order.append(kind)
        calls[kind] += 1
        seen.setdefault(t.tag, set()).add((kind, pc))

    for pc, kind in entrances(path, arm).items():
        t.m.uc.hook_add(UC_HOOK_CODE, hook, kind, begin=pc, end=pc)
    t.m.uc.ctl_flush_tb()
    return calls, seen


class Names(Compare):
    def reset(self, tag):
        super().reset(tag)

        def queue(u, op, p, n, v, _):
            if not self.active:
                return
            assert n == 8 and v == 1
            self.order.append("length")

        count = self.m.queue + 48
        self.hooks.append(
            self.m.uc.hook_add(UC_HOOK_MEM_WRITE, queue, begin=count, end=count + 7)
        )
        self.m.uc.ctl_flush_tb()

    def record(self, u, what):
        self.order.append(what)
        super().record(u, what)


class Effects(Trace):
    def record(self, u, what):
        self.order.append(what)
        super().record(u, what)

    def step(self, data, raw):
        self.order = []
        super().step(data, raw)
        if self.tag in (44, 56):
            spec = expected_trace(self.tag, self.arch, self.role)
            spec.insert(spec.index("registry"), "W")
            if self.old and self.tag == 44:
                spec.insert(spec.index("E.take"), "S")
            assert self.order == spec, ("effect", self.tag, self.order, spec)


def probe(path, arm, old):
    role = "capacity-first" if path and arm else "split"
    n = Names(path, arm, role)
    counts, entries = watch(n, path, arm)
    for tag in INDEX:
        n.order = []
        source = n.step(tag, "own.take")
        assert source == ("A" if tag == 59 else "B"), ("string source", tag, source)
        spec = n.verified[1].copy()
        if tag == 59:
            i = spec.index("player.take")
            spec[i:i] = ["W"] + ["S"] * old
        i = spec.index("own.take")
        spec[i:i] = ["W"] + ["S"] * old
        spec.insert(spec.index("queue.give"), "length")
        assert n.order == spec, ("string", tag, n.order, spec)
    assert counts == Counter(W=6, S=6 * old), ("name counts", counts)
    assert entries[51] == entries[53] == entries[55] and entries[60] < entries[59]
    assert entries[51].isdisjoint(entries[59])
    print("string", counts, {tag: sorted(e) for tag, e in entries.items()})
    role = "player" if path else "original"
    e = Effects(Room(arm, path, role), role)
    e.old = old
    counts, entries = watch(e, path, arm)
    e.run(False)
    assert counts == Counter(W=17, S=11 * old), ("effect counts", counts)
    assert entries[44].isdisjoint(entries[56])
    print("effect", counts, {tag: sorted(e) for tag, e in entries.items()})


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--players", required=True, type=Path)
    p.add_argument(
        "--previous",
        action="store_true",
        help="also require the candidate to call strong lookups",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    for arm in (True, False):
        probe(None, arm, False)
    seen = set()
    for profile in ("arm96", "arm99", "linux96v0", "linux99"):
        for name in ("baseline", "candidate"):
            path = args.players / profile / (name + ".so")
            data = path.read_bytes()
            check_producer(profile, data)
            check_symbols(
                profile,
                subprocess.check_output(["nm", "--defined-only", path], text=True),
            )
            digest = sha256(data).hexdigest()
            assert digest not in seen, ("duplicate", digest)
            seen.add(digest)
            print(profile, name, digest)
            probe(path, profile.startswith("arm"), args.previous or name == "baseline")
        print("checked", profile)
    print("checked four pairs", "both previous" if args.previous else "old and new")


if __name__ == "__main__":
    main()
