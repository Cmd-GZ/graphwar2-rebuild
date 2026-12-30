#!/usr/bin/env python3
"""Trace the backend's handoff to the broker in Linux x86-64 player builds.

Compare ordinary, traced and save-temps libraries before loading their IR.
Use a trusted Rust toolchain. No controlled IR variant is compiled or run.
The guest checks stub LAN and broker entry. Test polling separately."""

from argparse import ArgumentParser
import ctypes as C
from hashlib import sha256
from itertools import product
from pathlib import Path
import re
import subprocess

from broker_tick_return import EMPTY, REF, U64, q
from lan_tick_return import LAN, BROKER, POISON, body, edge, method, observe
from linux_oracle import _require as check
from loc_xrefs import Elf
from player_machine import (
    DI,
    DX,
    SP,
    Machine,
    backend_process_entry,
    player_elf_machines,
    rustc_196,
)


def frame(path, delta):
    tail = delta == 0
    ref = path is None
    m = Machine(REF if ref else path, reference=ref)
    if ref:
        check(m.rq(0x9BAC98) == 0x3C2530, "GOT control")
        first, lan, broker = map(m.rq, (0x9BA938, 0x9BBD40, 0x9BBD70))
        check((first, lan, broker) == (0x515DC0, 0x457790, 0x4588D0), "backend slots")
    else:
        first = backend_process_entry(m)
        check(first is not None, "expected a standalone backend")
        lan = method(m, LAN, "process")
        broker = method(m, BROKER, "process")
    code = body(m, first)
    a = edge(m, code, lan)
    b = edge(m, code, broker, ("jmp", "call"))
    check(
        a.address < b.address and b.mnemonic == ("jmp" if tail else "call"), "handoff"
    )
    if ref:
        check(b.address == 0x516177, "reference tail")
    state = m.alloc(608)
    m.wr(state, q(2))
    empty = EMPTY if ref or rustc_196(path) else U64 - 1
    token = m.alloc(64)
    start = m.STACK_BASE + m.STACK_SIZE - 0x2008
    calls = []

    def recorder(name, offset, ret, depth):
        def record(u):
            sp = u.reg_read(SP)
            check(u.reg_read(DI) == state + offset, name + " receiver")
            check(m.rq(sp) == ret, name + " return address")
            check(sp < start if depth is None else sp == start - depth, name + " stack")
            calls.append(name)
            u.reg_write(DX, POISON ^ 255)
            return POISON

        return record

    for pc, callback in [
        (lan, recorder("lan", 0x110, a.address + a.size, None)),
        (
            broker,
            recorder(
                "broker", 0x228, m.RET_SENTINEL if tail else b.address + b.size, delta
            ),
        ),
    ]:
        check(pc not in m.hooks, "duplicate callee")
        m.hooks[pc] = callback
        observe(m, pc, m._dispatch)
    for left, right in product((False, True), repeat=2):
        m.wr(state + 0x110, q(0 if left else empty))
        m.wr(state + 0x228, q(token if right else 0))
        calls.clear()
        m.invoke(first, state)
        check(calls == ["lan"] * left + ["broker"] * right, calls)
        check(
            m.uc.reg_read(SP) == start + 8 and m.rq(start) == m.RET_SENTINEL,
            "caller SP",
        )
    print(
        "transfer",
        hex(first),
        b.mnemonic,
        hex(b.address),
        "SP delta",
        hex(delta),
        "4 frames",
    )
    return first


class Pass:
    """Run the supplied rustc's tail-call pass on IR only. Do not execute the result."""

    def __init__(self, lib):
        llvm = C.CDLL(str(lib))
        ptr, out, text = C.c_void_p, C.POINTER(C.c_void_p), C.c_char_p

        def api(name, result, *args):
            func = getattr(llvm, "LLVM" + name)
            func.argtypes, func.restype = args, result
            return func

        self.context = api("ContextCreate", ptr)
        self.close = api("ContextDispose", None, ptr)
        self.buffer = api(
            "CreateMemoryBufferWithMemoryRangeCopy", ptr, text, C.c_size_t, text
        )
        self.free = api("DisposeMemoryBuffer", None, ptr)
        self.parse = api("ParseIRInContext2", C.c_int, ptr, ptr, out, out)
        self.dispose = api("DisposeModule", None, ptr)
        self.release = api("DisposeMessage", None, ptr)
        self.options = api("CreatePassBuilderOptions", ptr)
        self.drop_options = api("DisposePassBuilderOptions", None, ptr)
        self.run = api("RunPasses", ptr, ptr, text, ptr, ptr)
        self.show = api("PrintModuleToString", ptr, ptr)
        self.error = api("GetErrorMessage", ptr, ptr)
        self.drop_error = api("DisposeErrorMessage", None, ptr)
        version = api("GetVersion", None, *([C.POINTER(C.c_uint)] * 3))
        values = [C.c_uint() for _ in range(3)]
        version(*(C.byref(v) for v in values))
        self.version = ".".join(str(v.value) for v in values)

    def __call__(self, ir):
        buf = ir.encode()
        ctx, mod, msg = self.context(), C.c_void_p(), C.c_void_p()
        mem = self.buffer(buf, len(buf), b"backend")
        opts = self.options()
        try:
            if self.parse(ctx, mem, C.byref(mod), C.byref(msg)):
                try:
                    raise ValueError(C.string_at(msg).decode())
                finally:
                    self.release(msg)
            err = self.run(mod, b"verify,function(tailcallelim),verify", None, opts)
            if err:
                cause = self.error(err)
                try:
                    raise ValueError(C.string_at(cause).decode())
                finally:
                    self.drop_error(cause)
            result = self.show(mod)
            try:
                return C.string_at(result).decode()
            finally:
                self.release(result)
        finally:
            self.drop_options(opts)
            if mod:
                self.dispose(mod)
            self.free(mem)
            self.close(ctx)


ORDER = ("ReplayPlayer", "GameClient", "LanBroadcasterV6", "ServerBrokerHandler")
CALLS = r"Graphwar(" + "|".join(ORDER) + r")7process"


def tags(s):
    lines = re.findall(r"^  (tail )?call void @[^(\n]+" + CALLS, s, re.M)
    check(len(lines) == 4 and {key for _, key in lines} == set(ORDER), "process calls")
    values = {key: "T" if mark else "-" for mark, key in lines}
    return "".join(values[key] for key in ORDER)


def history(log, symbol, unit, old, lto_off, explicit):
    dumps = re.findall(
        r"^; \*\*\* IR Dump (Before|After) TailCallElimPass on ([^ ]+) \*\*\*\n(?:;[^\n]*\n)*(define.+?^\})",
        log,
        re.M | re.S,
    )
    expected = (
        ["----", "TTTT", "TTTT", "TTTT"] if unit else ["----", "TT--", "TT--", "TT--"]
    )
    if not unit and not lto_off:
        expected.extend(["TT--"] * 2)
        if old:
            expected[3:] = ["TTTT"] * 3
    check(len(dumps) == len(expected), "pass count")
    slots = (
        [6, 5] if unit else [6, 6] if lto_off else [7, 5, 5] if explicit else [6, 6, 5]
    )
    check(not explicit or (not unit and not lto_off), "drop control profile")
    check(
        [fn.count(" = alloca ") for _, _, fn in dumps]
        == [k for n in slots for k in (n, n)],
        "stack slots",
    )
    for i, (moment, callee, fn) in enumerate(dumps):
        check(
            moment == ("Before", "After")[i % 2]
            and callee == symbol
            and fn.startswith("define void @" + symbol + "("),
            "pass identity",
        )
        check(tags(fn) == expected[i], ("marks", i, tags(fn)))
    machine = re.findall(
        r"^# Machine code for function ([^:]+):.*?^# End machine code for function \1\.",
        log,
        re.S | re.M,
    )
    check(machine == [symbol], "machine code owner")
    ops = re.findall(r"^  (CALL64m|TCRETURNmi64) [^\n]+@[^(\n]+" + CALLS, log, re.M)
    last = "TCRETURNmi64" if expected[-1] == "TTTT" else "CALL64m"
    check(
        len(ops) == 4
        and {k: v for v, k in ops} == dict(zip(ORDER, ["CALL64m"] * 3 + [last])),
        ops,
    )
    print("TRE", *expected, last, "allocas", *slots)
    return expected[-1]


def drops(s):
    # LLVM bitcode can discard local names. Use the four independent 8-byte slots.
    slots = set(re.findall(r"^  (%[\w.]+) = alloca \[8 x i8\]", s, re.M))
    pairs = re.findall(
        r"^  (?:call|invoke) void @([^(\n]+drop_slow[^(]*?)\([^\n]*?dereferenceable\(8\) (%[\w.]+)\)",
        s,
        re.M,
    )
    check(
        len(set(pairs)) == 4
        and len({n for n, _ in pairs}) == 4
        and {slot for _, slot in pairs} == slots,
        "Rc slots",
    )
    return [declaration(s, name, 8) for name in sorted(dict(pairs))]


def declaration(ir, name, width):
    [line] = re.findall(r"^declare .+?@" + re.escape(name) + r"\(.*", ir, re.M)
    check(
        "align 8 " in line
        and line.count("dereferenceable(") == 1
        and f"dereferenceable({width})" in line,
        name,
    )
    return line


def cleanup(s, old):
    slots = set(re.findall(r"^  (%[\w.]+) = alloca \[24 x i8\]", s, re.M))
    [name] = re.findall(
        r"^  invoke void @[^(\n]+5clone[^(\n]*\([^\n]*?sret\(\[24 x i8\]\)[^,]* (%[\w.]+),",
        s,
        re.M,
    )
    check(name in slots, "cloned name")
    raw = set(
        re.findall(
            r"^  invoke void @([^\n(]*drop[^\n(]*)\([^\n]*?dereferenceable\(24\) "
            + re.escape(name)
            + r"\)",
            s,
            re.M,
        )
    )
    normal = sorted(n for n in raw if "4drop" in n)
    [other] = raw - set(normal)
    check(("drop_in_place" if old else "drop_glue") in other, other)
    check(
        len(normal) == (1 if old else 2)
        and sum("raw_vec" in n for n in normal) == int(not old),
        normal,
    )
    check(sum("3vec" in n or "alloc..vec.." in n for n in normal) == 1, normal)
    return [declaration(s, n, 16 if "raw_vec" in n else 24) for n in normal + [other]]


def trial(ir, compile_ir, annotated, extra, old):
    # Reset only these four calls. Do not execute the altered module.
    lines = drops(ir)
    for line in lines:
        check(
            ("captures(none)" in line) == annotated
            and (" readonly " in line) == annotated,
            "unexpected Rc attributes",
        )
    if extra:
        lines += cleanup(ir, old)
    baseline = re.sub(
        r"(?m)^  tail call void (?=@[^(\n]+" + CALLS + r")", "  call void ", ir
    )
    check(tags(baseline) == "----", "reset")
    check(tags(compile_ir(baseline)) == tags(ir), "baseline replay")
    count = 0
    marked = 0
    for read in (False, True):
        for flags in product((False, True), repeat=len(lines)):
            text = baseline
            for line, flag in zip(lines, flags):
                value = line.replace(" captures(none)", "").replace(" readonly", "")
                if flag:
                    value = value.replace(
                        " dereferenceable(", " captures(none) dereferenceable("
                    )
                if read:
                    value = value.replace(" align 8", " readonly align 8")
                check(text.count(line) == 1, "declaration")
                text = text.replace(line, value)
            actual = tags(compile_ir(text))
            eligible = all(flags[:-1] if extra else flags)
            check(actual == ("TTTT" if eligible else "TT--"), (flags, read, actual))
            marked += int(eligible)
            count += 1
    print(count, "attribute controls,", marked, "marked all four")


def extract(path, symbol):
    return subprocess.check_output(
        ["llvm-extract", "-S", "--func=" + symbol, path, "-o", "-"], text=True
    )


def stages(folder, symbol, units, off, old):
    # The optional allocator shim is not a codegen unit of the root crate.
    modules = list(folder.glob("gw2_rebuild.*-cgu.*.rcgu.bc"))
    check(len(modules) == units, ("CGUs", len(modules)))
    [source] = [
        p
        for p in modules
        if re.search(
            r"^\S+ [Tt] " + re.escape(symbol) + r"$",
            subprocess.check_output(["llvm-nm", "--defined-only", p], text=True),
            re.M,
        )
    ]
    mark = source.with_suffix(".thin-lto-after-import.bc")
    if units == 16 and not off:
        for phase, expected in [("internalize", False), ("import", old)]:
            data = extract(
                source.with_suffix(".thin-lto-after-" + phase + ".bc"), symbol
            )
            check(tags(data) == "TT--", phase)
            for line in drops(data):
                check(
                    ("captures(none)" in line) == expected
                    and (" readonly " in line) == expected,
                    phase,
                )
    else:
        check(not mark.exists(), "unexpected ThinLTO")
    print("IR unit", source.name, sha256(source.read_bytes()).hexdigest())
    return extract(source, symbol)


def function(path):
    nm = subprocess.check_output(["nm", "-S", "--defined-only", path], text=True)
    [(start, size, symbol)] = re.findall(
        r"^([0-9a-f]+) ([0-9a-f]+) [Tt] (\S*15GraphwarBackend7process\S*)$", nm, re.M
    )
    return symbol, int(start, 16), Elf(path).read(int(start, 16), int(size, 16))


def main():
    cli = ArgumentParser(allow_abbrev=False, description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--units", type=int, choices=(1, 16), required=True)
    cli.add_argument("--lto-off", action="store_true")
    cli.add_argument("--explicit-drop", action="store_true")
    cli.add_argument("--negative", action="store_true")
    for name in ("rustc", "player", "traced", "log", "saved", "ir"):
        cli.add_argument("--" + name, type=Path, required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    old = rustc_196(args.player)
    unit = args.units == 1
    target = "1.96.0" if old else "1.99.1"
    version = subprocess.check_output([args.rustc, "-vV"], text=True)
    check(
        "release: " + target + "\n" in version
        and "host: x86_64-unknown-linux-gnu" in version,
        version,
    )
    comment = subprocess.check_output(
        ["readelf", "-p", ".comment", args.player], text=True
    )
    check(
        "rustc version " + version.splitlines()[0].removeprefix("rustc ") in comment,
        "ELF producer",
    )
    root = Path(
        subprocess.check_output([args.rustc, "--print", "sysroot"], text=True).strip()
    )
    [lib] = root.glob("lib/libLLVM.so.*")
    run = Pass(lib)
    check("LLVM version: " + run.version + "\n" in version, run.version)
    check(player_elf_machines([args.player])[args.player] == 62, "Linux x86-64 only")
    check(
        not args.player.samefile(args.traced)
        and args.player.read_bytes() == args.traced.read_bytes(),
        "diagnostics changed the ELF",
    )
    symbol, pc, code = function(args.player)
    check(
        code
        and not args.player.samefile(args.saved)
        and args.player.read_bytes() == args.saved.read_bytes(),
        "saved intermediates changed the ELF",
    )
    print(target, run.version, "process", hex(pc), len(code), sha256(code).hexdigest())
    log = args.log.read_text()
    final = history(log, symbol, unit, old, args.lto_off, args.explicit_drop)
    llvm = stages(args.ir, symbol, args.units, args.lto_off, old)
    extra = args.lto_off and not unit
    check(tags(llvm) == final, "IR and last TRE differ")
    trial(llvm, run, final == "TTTT", extra, old)
    delta = 0 if final == "TTTT" else (0xA0 if args.lto_off else 0x80)
    frame(None, 0)
    check(frame(args.player, delta) == pc, "backend entry")
    if args.negative:
        for case in (
            lambda: history(
                log.replace("IR Dump Before", "IR Dump After", 1),
                symbol,
                unit,
                old,
                args.lto_off,
                args.explicit_drop,
            ),
            lambda: history(
                log.replace("GraphwarServerBrokerHandler7process", "Broker7process", 1),
                symbol,
                unit,
                old,
                args.lto_off,
                args.explicit_drop,
            ),
            lambda: history(
                log, "changed", unit, old, args.lto_off, args.explicit_drop
            ),
            lambda: history(
                log, symbol, not unit, old, args.lto_off, args.explicit_drop
            ),
            lambda: history(
                log, symbol, unit, old, args.lto_off, not args.explicit_drop
            ),
            lambda: trial(llvm, run, final != "TTTT", extra, old),
            lambda: frame(args.player, 0 if delta else 0x80),
        ):
            try:
                case()
            except AssertionError:
                continue
            raise ValueError("accepted altered evidence")
        print("Rejected 7 negative controls")


if __name__ == "__main__":
    main()
