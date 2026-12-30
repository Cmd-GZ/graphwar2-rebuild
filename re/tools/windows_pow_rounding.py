"""Observe x87 power rounding through the ordinary Windows expression evaluator."""

import argparse
import ctypes as C
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import windows_player_math as player
from windows_path_probe import Oracle, number

INPUTS = (
    ("sqrt", 0x3FF0000000000003, 0x3FE0000000000000),
    ("exp2", 0x4000000000000000, 0x3CC14FF58BD00000),
    ("p1", 0x4022891BE917BB68, 0x40300000000008C2),
    ("p2", 0x40198F3BB1B19540, 0x4030000000000551),
    ("p3", 0x4020F64CD834F37D, 0x40300000000004E6),
)
CWS = (0x027F, 0x037F)
POWER = [(8, 0), (0, 0), (1, 0)]


def cases():
    for label, x, y in INPUTS:
        for at in (-1, 0, 1):
            yield (
                label,
                at,
                x + (at if label == "sqrt" else 0),
                y + (at if label != "sqrt" else 0),
            )


def extended(raw):
    """The rounding cases only use positive normal binary80 intermediates."""
    if not re.fullmatch(r"[0-9a-f]{20}", raw):
        raise ValueError("invalid binary80")
    exponent, significand = divmod(int(raw, 16), 1 << 64)
    if not (0 < exponent < 0x7FFF and significand >= 1 << 63):
        raise ValueError("expected a positive normal binary80")
    return significand * Fraction(2) ** (exponent - 16383 - 63)


def nearest(value, precision):
    """Round a positive dyadic rational, ties to even, with no exponent clamp."""
    if value <= 0 or value.denominator.bit_count() != 1:
        raise ValueError("expected positive dyadic")
    shift = value.numerator.bit_length() - value.denominator.bit_length()
    unit = Fraction(2) ** (shift + 1 - precision)
    return round(value / unit) * unit


def verify(name, x, y, precision, row):
    # Take FYL2X and F2XM1 from the trace, not from the host math library.
    if name == "sqrt":
        result = extended(row["root"])
        half = Fraction(1, 1 << precision)
        if not (
            1 <= result < 2
            and nearest(result, precision) == result
            and (result - half) ** 2 < x < (result + half) ** 2
        ):
            raise ValueError("wrong square root")
    else:
        log = extended(row["log2"])
        product = nearest(log * y, precision)
        delta = extended(row["expm1"])
        if not (
            1 <= log < 4
            and (name != "exp2" or log == 1)
            and extended(row["product"]) == product
            and extended(row["fraction"]) == product - int(product)
            and delta < 1
        ):
            raise ValueError("wrong product or fraction")
        result = nearest(1 + delta, precision) * (1 << int(product))
        if extended(row["scaled"]) != result:
            raise ValueError("wrong sum or scale")
    if nearest(result, 53) != number(int(row["f64"], 16)):
        raise ValueError("wrong final rounding")


def native(lines):
    """Compare every rounding row with the first CPU, retaining both controls."""
    inputs = {
        (f"{cw:04x}", name, str(i)): (f"{x:016x}", f"{y:016x}")
        for name, i, x, y in cases()
        for cw in CWS
    }
    cpus, kinds = {}, {}
    for line in lines:
        header = re.match(
            r"cpu=(0|[1-9][0-9]*) type=([0-9a-f]{2}) cw=(027f|037f) ", line
        )
        if not header:
            raise ValueError("invalid CPU row")
        cpu, kind, word = header.groups()
        if kinds.setdefault(cpu, kind) != kind:
            raise ValueError("inconsistent CPU type")
        rows = cpus.setdefault(cpu, {})
        tail = line[header.end() :]
        if tail.startswith(("line=", "x=")):
            # The original eight control rows are checked by compare_windows_math.
            continue
        pairs = [s.split("=", 1) for s in tail.split()]
        row = dict(pairs)
        name = row.pop("case", None)
        key = word, name, row.pop("step", None)
        x, y = row.pop("x", ""), row.pop("y", "")
        if (x, y) != inputs.get(key):
            raise ValueError("unexpected power input")
        columns = (
            {"root"}
            if name == "sqrt"
            else {"log2", "product", "fraction", "expm1", "scaled"}
        )
        if (
            len(pairs) != len(row) + 4
            or set(row) != columns | {"f64"}
            or not re.fullmatch("[0-9a-f]{16}", row["f64"])
        ):
            raise ValueError("invalid rounding stages")
        if key in rows:
            raise ValueError("duplicate power measurement")
        rows[key] = row
    if not cpus:
        raise ValueError("empty power trace")
    results = next(iter(cpus.values()))
    if results.keys() != inputs.keys() or any(
        rows != results for rows in cpus.values()
    ):
        raise ValueError("inconsistent CPUs or incomplete power trace")
    ref = {cw: {} for cw in CWS}
    logs, powers = {}, {}
    for key, (x, y) in inputs.items():
        word, label, step = key
        cw = int(word, 16)
        row = results[key]
        if label != "sqrt" and logs.setdefault(x, row["log2"]) != row["log2"]:
            raise ValueError("inconsistent logarithm")
        if (
            label != "sqrt"
            and powers.setdefault(row["fraction"], row["expm1"]) != row["expm1"]
        ):
            raise ValueError("inconsistent F2XM1 for the same argument")
        verify(
            label,
            Fraction(number(int(x, 16))),
            Fraction(number(int(y, 16))),
            53 if cw == 0x027F else 64,
            row,
        )
        ref[cw][label, int(step)] = int(row["f64"], 16)
    return ref


def collect(image, adapter, word):
    if adapter.x87_select(word) != word:
        raise ValueError("x87 precision change failed")
    rows = {}
    for name, move, x, y in cases():
        args = number(x), number(y), 0.0
        for index, bits in enumerate((x, y)):
            if image.eval([(index, 0)], *args) != (bits, 1):
                raise ValueError("argument control")
        actual, cursor = image.eval(POWER, *args)
        if cursor != len(POWER) or adapter.x87_control_word() != word:
            raise ValueError("precision or cursor changed")
        rows[name, move] = actual
    if len(rows) != 15:
        raise ValueError("incomplete")
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for field in ("original", "x87", "cpu"):
        p.add_argument("--" + field, required=True, type=Path)
    p.add_argument("--player", required=True, action="append", type=Path)
    p.add_argument("--check", action="store_true", required=True)
    args = p.parse_args()
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        p.error("Windows x64 required")
    ref = native(args.cpu.read_text(encoding="ascii").splitlines())
    hashes = {sha256(args.original.read_bytes()).digest()}
    libraries = [Oracle(args.original)]
    for path in args.player:
        digest = sha256(path.read_bytes()).digest()
        if digest in hashes:
            p.error("duplicate library")
        hashes.add(digest)
        address, abi = player.entry(path)
        libraries.append(player.Player(path, address, abi))
    ctrl = C.CDLL(str(args.x87.resolve()), winmode=0x1100)
    ctrl.x87_control_word.argtypes = ()
    ctrl.x87_select.argtypes = (C.c_uint16,)
    ctrl.x87_control_word.restype = ctrl.x87_select.restype = C.c_uint16
    initial = ctrl.x87_control_word()
    if initial not in CWS:
        p.error("unexpected incoming precision")
    try:
        for word in (*CWS, *reversed(CWS)):
            for i, library in enumerate(libraries):
                got = collect(library, ctrl, word)
                if got != ref[word]:
                    changed = [k for k, v in got.items() if ref[word][k] != v]
                    raise ValueError(("power mismatch", i, word, changed))
        for (label, step), a in ref[CWS[0]].items():
            print(label, step, f"{a:016x}", f"{ref[CWS[1]][label, step]:016x}")
    finally:
        if ctrl.x87_select(initial) != initial or ctrl.x87_control_word() != initial:
            raise ValueError("precision not restored")
    print(
        "PASS original and",
        len(args.player),
        "players, 15 pairs per word, twice",
        f"restored={initial:04x}",
    )


if __name__ == "__main__":
    main()
