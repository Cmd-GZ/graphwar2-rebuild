"""Validate pending-list observations independently of the Android emulator."""

from pathlib import Path
import re

from pending_manifest import check_matrix

# The compiler matrices and the transport controls use separate profiles.
SCHEDULES = ("B", "B-no-pre", "C-no-post", "C-neither")
LEGACY_SCHEDULES = ("legacy-plain", "legacy-no-pre", "legacy-no-post", "legacy-neither")
NO_PRE = ("B-no-pre", "C-neither")
ORDER = {
    "A": "cap ptr release len drop",
    "B": "len cap ptr release drop",
    "B-no-pre": "len cap ptr release drop",
    "C-1.96": "cap ptr len release drop",
    "C-1.99": "cap ptr len release drop",
    "C-no-post": "cap ptr len release drop",
    "C-neither": "cap ptr len release drop",
    "legacy-plain": "cap ptr release len drop",
    "legacy-no-pre": "len cap ptr release drop",
    "legacy-no-post": "release cap ptr len drop",
    "legacy-neither": "cap ptr len release drop",
}
SPAN = {
    "A": "str str ldr ldr str subs str",
    "B": "str sub subs str str str",
    "B-no-pre": "str ldr str sub str ldr subs str",
    "C-1.96": "str str ldr sub str ldr subs str",
    "C-1.99": "str str ldr ldr sub subs str str",
    "C-no-post": "str str sub subs str str",
    "C-neither": "str ldr str ldr sub str ldr subs str",
    "legacy-plain": "str str ldr ldr str subs str",
    "legacy-no-pre": "str ldr str sub str ldr ldr subs str",
    "legacy-no-post": "str ldr ldr str str subs str",
    "legacy-neither": "str ldr str ldr sub str ldr ldr subs str",
}


def check(condition, reason):
    if not condition:
        raise AssertionError(reason)


def add_matrix_args(parser):
    group = parser.add_mutually_exclusive_group()
    for flag, version in (
        ("--scheduler-matrix", "1.99.1"),
        ("--legacy-scheduler-matrix", "1.96.0"),
    ):
        group.add_argument(
            flag,
            type=Path,
            action="extend",
            nargs=4,
            metavar=("NORMAL", "NO_PRE", "NO_POST", "NEITHER"),
            help=f"Rust {version} pending_build.sh series: plain.so early.so late.so both.so",
        )


def check_matrix_args(parser, args, ordinary):
    paths = args.scheduler_matrix or args.legacy_scheduler_matrix
    if not paths:
        return
    if any(ordinary):
        parser.error("run the scheduler experiment separately")
    legacy = bool(args.legacy_scheduler_matrix)
    try:
        check_matrix(paths, legacy=legacy)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    from pending_boundaries import SAMPLES, entries

    profile = SAMPLES["96b" if legacy else "99c"]
    for path in paths:
        entries(path, *profile[1:])


def inspect_stores(order, stores, actual):
    """Constrain every instruction between the first write and the final Rc decrement."""
    check(order in ORDER, ("unknown order", order))
    check(
        [name for name, pc in stores] == ORDER[order].split(),
        ("store order", order, stores),
    )
    sites = dict(stores)
    check(sites["cap"] == sites["ptr"] and len(set(sites.values())) == 4, "pair store")
    check(
        [op for pc, size, op, args in actual] == SPAN[order].split(),
        ("unexpected publication span", actual),
    )
    check(
        [pc for pc, _, op, _ in actual if op == "str"]
        == [pc for name, pc in stores if name != "ptr"],
        "unexpected writes",
    )
    start = stores[0][1]
    check(
        all(
            size == 4 and pc == start + i * 4
            for i, (pc, size, _, _) in enumerate(actual)
        ),
        "discontinuous publication span",
    )


# The first basic block after the length check distinguishes even plain vs late.
FINGERPRINT = dict(plain="LMSA", early="LSMA", late="MLSA", both="LSAM")


def check_read_block(label, rows):
    if label in ("plain", "late"):
        fields = ("x9, [x21, #0x68]", "x8, xzr", "x10, x12, #1", "x11, x9, #4")
    else:
        fields = ("x8, [x21, #0x68]", "x11, xzr", "x9, x12, #1", "x10, x8, #4")
    pairs = zip(("ldr", "mov", "sub", "add"), fields, strict=True)
    ops = dict(zip("LMSA", pairs, strict=True))
    check(rows == [ops[k] for k in FINGERPRINT[label]], ("first block", label, rows))


def inline_result(status, rejected, reason):
    """Distinguish an unavailable definition from a cost-based refusal."""
    if (status, rejected, reason) == (
        "missed",
        "will not be ",
        "because its definition is unavailable",
    ):
        return None
    match = re.fullmatch(
        r"(with|because too costly to inline) \(cost=(-?\d+), threshold=250\)", reason
    )
    if not match:
        raise AssertionError(("unexpected inline reason", reason))
    cost = int(match[2])
    expected = (
        ("success", None, "with")
        if cost < 250
        else ("missed", "not ", "because too costly to inline")
    )
    check(
        (status, rejected, match[1]) == expected,
        ("inline decision", status, rejected, reason),
    )
    return cost


def split_sender_offset(block, target, high):
    """Inspect the caller, independently of the port payload and return value."""
    insns = [(op, arg) for _, _, op, arg in block]
    if not any(arg.startswith(("x1, x2,", "x3, x29,")) for _, arg in insns):
        return None
    frame = 0xB0 if high else 0xC0
    expected = [
        ("mov", "x8, #-0x8000000000000000" if high else "x8, #-1"),
        ("ldp", "x1, x2, [x19]"),
        ("stur", f"x8, [x29, #-{frame:#x}]"),
        ("sub", "x0, x29, #0x30"),
        ("sub", f"x3, x29, #{frame:#x}"),
        ("bl", f"#{target:#x}"),
        ("ldur", "x1, [x29, #-0x30]"),
    ]
    check(insns == expected, ("split sender ABI", insns))
    return frame


def check_roles(result, edges, first, publisher):
    check(result[:2] == (edges, first), ("reader or calls", result))
    check(re.fullmatch(publisher + r":[0-9a-f]+", result[4]), ("publisher", result))
