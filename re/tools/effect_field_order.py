#!/usr/bin/env python3
"""Check six disposable EffectInfo arms on two Linux and two Android profiles.

Only the expected tag 44 field order differs between the diagnostic variants.
Keep the ordinary ingress test and the independent Android route probes strict.
"""

from argparse import ArgumentParser
import gc
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import re
import subprocess

from effect_ingress import FIELDS, Room, Trace, expected_trace
from arm_effect_window import verify_loads
from player_machine import player_elf_machines

VARIANTS = ("plain", "order", "plainpos", "orderpos", "field", "locals")
CASES = {
    "linux96": ("12345", "34125", "34512", "34512", "31254", "31254"),
    "linux99": ("12345", "34125", "34512", "34512", "31254", "31254"),
    "arm96": ("12534", "34125", "12534", "34125", "12534", "12534"),
    "arm99": ("12534", "34125", "34125", "34125", "12534", "12534"),
}


HANDLER_SHA = "ef381d9ccb6f5dabfd88bc5c21687044f9ca76929c1ffcef77426e87aa47afcd"
PRODUCER = {
    "96": "1.96.0 (ac68faa20 2026-05-25)",
    "99": "1.99.1 (58cf8f9c3 2026-10-13)",
}


def variants(source):
    start = source.index(
        "            // Consume the payload even though all its fields are Copy.\n            GraphwarEvent::EffectInfo(\n"
    )
    end = source.index("            GraphwarEvent::AxisModeInfo(e)", start)
    base = source[start:end]
    borrow = base[
        base.index("                manager!(modules, GraphwarEffectManager)") :
    ]
    match = "            GraphwarEvent::EffectInfo(e) => {\n"
    coords = "                    pos_x,\n                    pos_y,\n"
    ids = "                    effect_id,\n                    start_tick,\n"
    values = "effect_id, [pos_x, pos_y], effect_type, start_tick"
    fields = "effect_id start_tick pos_x pos_y effect_type".split()
    assert base.count(coords + ids) == borrow.count(values) == 1
    order = base.replace(coords + ids, ids + coords)

    def pos(text):
        return text.replace(
            borrow,
            "                let pos = [pos_x, pos_y];\n"
            + borrow.replace("[pos_x, pos_y]", "pos"),
        )

    field = match + borrow.replace(
        values, "e.effect_id, [e.pos_x, e.pos_y], e.effect_type, e.start_tick"
    )
    local = (
        match + "".join(f"                let {k} = e.{k};\n" for k in fields) + borrow
    )
    arms = (base, order, pos(base), pos(order), field, local)
    assert len(set(arms)) == len(VARIANTS)
    return {
        key: source[:start] + branch + source[end:]
        for key, branch in zip(VARIANTS, arms, strict=True)
    }


DISPATCH = (
    r"\w+26GraphwarRemoteEventHandler26handle_server_remote_event(?:17h[0-9a-f]+E)?"
)
INLINED = {
    "plain": "12345",
    "plainpos": "12345",
    "order": "34125",
    "orderpos": "34125",
    "field": "31254",
    "locals": "31254",
}
SCHED = (
    "After AArch64 Instruction Selection (aarch64-isel)",
    "Before Machine Instruction Scheduler (machine-scheduler)",
    "After Machine Instruction Scheduler (machine-scheduler)",
    "Before PostRA Machine Instruction Scheduler (postmisched)",
    "After PostRA Machine Instruction Scheduler (postmisched)",
)
LOADS = {
    "LDRDui": (8,),
    "LDPDi": (8, 8),
    "LDRWui": (4,),
    "LDPWi": (4, 4),
    "LDRBBui": (1,),
    "LDURQi": (8, 8),
}
WIDTH = {8: 8, 16: 8, 24: 4, 28: 4, 32: 1}


def encode(seq):
    assert sorted(seq) == sorted(WIDTH.items()), seq
    return "".join(str(FIELDS[44].index(n)) for n, _ in seq)


def ir_order(body):
    found = []
    for block in body.split("\n\n"):
        if "GraphwarModuleContainer13get_module_wk" not in block:
            continue
        fields = dict(
            re.findall(
                r"  (%\d+) = getelementptr [^\n]*?i8, ptr %0, i64 (\d+)\n", block
            )
        )
        seq = [
            (int(fields[q]), {"i8": 1, "i32": 4, "double": 8}[op])
            for op, q in re.findall(
                r"  %\d+ = load (double|i32|i8), ptr (%\d+),", block
            )
            if q in fields
        ]
        if sorted(n for n, _ in seq) == list(WIDTH):
            found.append(encode(seq))
    assert len(found) == 1, found
    return found[0]


def machine_order(body):
    rows = body.splitlines()
    [center] = [
        i for i, line in enumerate(rows) if re.search(r"LDRBBui .*, 32 ::", line)
    ]
    pattern = re.compile(
        r"\b(" + "|".join(LOADS) + r") (?:renamable )?([%$]\w+)(?::\w+)?, (\d+) ::"
    )
    middle = pattern.search(rows[center])
    assert middle and center >= 10
    seq = []
    for line in rows[center - 10 : center + 9]:
        m = pattern.search(line)
        if not m or m[2] != middle[2] or "from %ir." not in line:
            continue
        widths = LOADS[m[1]]
        start = int(m[3]) * (1 if m[1] == "LDURQi" else widths[0])
        for width in widths:
            seq.append((start, width))
            start += width
    return encode(seq)


def equivalent(groups, expected):
    # Ignore only the per-module LLVM promotion suffix. Never use this
    # comparison in place of exact equality of the traced and untraced ELF.
    assert len(groups) == len(expected) == 6
    for i, j in combinations(range(6), 2):
        assert (groups[i] == groups[j]) == (expected[i] == expected[j]), (
            i,
            j,
            expected,
        )


def fingerprint(rows):
    return sha256(
        re.sub(
            r"\.llvm\.\d+", ".llvm.ID", "\n".join(body for _, _, body in rows)
        ).encode()
    ).digest()


def stages(src):
    on = re.findall(
        r"^; \*\*\* IR Dump (Before|After) InlinerPass on \(("
        + DISPATCH
        + r")\) \*\*\*\n(.*?)^\}",
        src,
        re.M | re.S,
    )
    assert [stage for stage, _, _ in on] == ["Before", "After"] * 2
    machine = re.findall(
        r"^# \*\*\* IR Dump ([^\n]+) \*\*\*:\n# Machine code for function ("
        + DISPATCH
        + r"):(.*?)^# End machine code for function \2\.",
        src,
        re.S | re.M,
    )
    assert [stage for stage, _, _ in machine] == list(SCHED)
    assert len({name for _, name, _ in on + machine}) == 1
    order = tuple(ir_order(body) for _, _, body in on) + tuple(
        machine_order(body) for _, _, body in machine
    )

    return order, fingerprint(on), fingerprint(machine)


def check_android(role, variant, path, order):
    traced = path.with_name("trace-" + path.name)
    assert not path.samefile(traced) and path.read_bytes() == traced.read_bytes(), (
        traced
    )
    actual, ir, machine = stages(traced.with_suffix(".log").read_text())
    before = INLINED[variant]
    mid = "34512" if role == "arm99" and variant.endswith("pos") else before
    pre = "12534" if mid == "31254" else "12345" if mid == "34512" else mid
    assert actual == (before,) * 4 + (mid,) * 2 + (pre,) * 2 + (order,), actual
    print("stages", *actual)
    return ir, machine


def check_producer(path, role):
    comments = subprocess.check_output(["readelf", "-p", ".comment", path], text=True)
    assert re.findall(r"rustc version (.+)", comments) == [PRODUCER[role[-2:]]]
    if role.startswith("arm"):
        expected = "11889484" if role == "arm96" else "12470979"
        assert re.findall(r"Android \(([0-9]+),", comments) == [expected]


def file_hashes(folder, arm):
    modes = [*VARIANTS, "repeat"]
    if arm:
        modes.extend("trace-" + v for v in VARIANTS)
    names = [f"variants/{v}.rs" for v in VARIANTS]
    names += [f"./{v}.{ext}" for v in modes for ext in ("so", "log")]
    return {k: sha256((folder / k).read_bytes()).hexdigest() for k in names}


def verify_list(rows, actual):
    # Never use file names from the caller's manifest to open files.
    assert sorted(rows) == sorted(f"{h}  {p}" for p, h in actual.items()), (
        "wrong or missing artifact"
    )


def check_inputs(folder, arm, negative):
    rows = (folder / "SHA256SUMS").read_text().splitlines()
    actual = file_hashes(folder, arm)
    verify_list(rows, actual)
    assert actual["variants/plain.rs"] == HANDLER_SHA
    files = variants((folder / "variants/plain.rs").read_text())
    for name, src in files.items():
        assert actual[f"variants/{name}.rs"] == sha256(src.encode()).hexdigest()
    assert not (folder / "repeat.so").samefile(folder / "plain.so")
    assert actual["./plain.so"] == actual["./repeat.so"]
    if negative:
        pairs = [
            ("variants/field.rs", "variants/locals.rs"),
            ("./field.so", "./locals.so"),
        ]
        if arm:
            pairs.append(("./trace-field.log", "./trace-locals.log"))
        for a, b in pairs:
            swapped = dict(actual)
            swapped[a], swapped[b] = swapped[b], swapped[a]
            try:
                verify_list(rows, swapped)
            except AssertionError:
                continue
            raise AssertionError(("accepted swap", a, b))
        print("rejected swaps", len(pairs))


def read_window(probe, reference=False):
    observed, addresses, _ = probe.examples[44]
    pcs = tuple(dict.fromkeys(int(s, 16) for s in addresses[1:6]))
    code = probe.m.rd(pcs[0], 12)
    verify_loads(code, pcs, tuple(observed[1:6]), reference=reference)
    return code


class Diagnostic(Trace):
    def verify_ingress(self, log, tag):
        if tag != 44 or self.variant == "plain":
            return super().verify_ingress(log, tag)
        expected = expected_trace(tag, self.arch, self.role)
        assert sorted(self.order) == list("12345") and expected[6] == "registry", (
            "ingress schema"
        )
        expected[1:6] = [FIELDS[44][int(i)] for i in self.order]
        assert log == expected, ("ingress", self.variant, self.arch, tag, log, expected)


def main():
    cli = ArgumentParser(allow_abbrev=False, description=__doc__)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument(
        "--variants",
        type=Path,
        help="write disposable Rust inputs under a new directory",
    )
    cli.add_argument("--source", type=Path, help="tag 44 handler input for --variants")
    cli.add_argument("--negative", action="store_true")
    for role in CASES:
        cli.add_argument("--" + role, type=Path)
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    roots = [getattr(args, role) for role in CASES]
    if args.variants:
        if any(roots) or args.negative:
            cli.error("generate and check separately")
        source = (
            args.source
            or Path(__file__).resolve().parents[2]
            / "src/graphwar_remote_event_handler.rs"
        )
        if sha256(source.read_bytes()).hexdigest() != HANDLER_SHA:
            cli.error("expected the handler at 1cdfe7a1")
        files = variants(source.read_text())
        args.variants.mkdir()
        for key, source in files.items():
            (args.variants / (key + ".rs")).write_text(source)
        return
    if args.source:
        cli.error("--source requires --variants")
    if not all(roots):
        cli.error("provide all four directories")
    sets = {
        role: [getattr(args, role) / (k + ".so") for k in VARIANTS] for role in CASES
    }
    machines = player_elf_machines(*sets.values())
    ref = Trace(Room(True, None, "original"), "original")
    ref.run(args.negative)
    assert ref.calls == {13: 1, 44: 11}
    original = read_window(ref, reference=True)
    del ref
    gc.collect()
    for role, paths in sets.items():
        arm = role.startswith("arm")
        check_inputs(paths[0].parent, arm, args.negative)
        pairs = []
        for variant, path, order in zip(VARIANTS, paths, CASES[role], strict=True):
            print(role, variant, order, flush=True)
            assert machines[path] == (183 if arm else 62)
            check_producer(path, role)
            if arm:
                pairs.append(check_android(role, variant, path, order))
            probe = Diagnostic(Room(arm, path, "player"), "player")
            probe.variant = variant
            probe.order = order
            probe.run(args.negative)
            observed = probe.examples[44][0]
            assert observed[:6] == [0] + [FIELDS[44][int(i)] for i in order]
            assert probe.calls == {13: 1, 44: 11, 56: 6}
            assert len(probe.effect_calls) == (0 if role == "arm96" else 11)
            if arm:
                same = read_window(probe) == original
                assert same == (role == "arm99" and variant.endswith("pos")), (
                    role,
                    variant,
                    same,
                )
                print("same 12 bytes", same)
            del probe
            gc.collect()
        if arm:
            irs, machines_after = zip(*pairs, strict=True)
            equivalent(irs, "ABCDEE")
            equivalent(machines_after, "ABABCC" if role == "arm96" else "ABCCDD")
            print(role, "IR and machine dump groups checked")
    print(len(machines), "libraries checked")


if __name__ == "__main__":
    main()
