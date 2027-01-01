"""C-38 and C-45 record checks shared by the image probes and synthetic tests."""

import re
from struct import unpack


def _require(cond, msg):
    if not cond:
        raise AssertionError(msg)


def expect_rejection(expected, check, *args):
    """Only the intended failing predicate satisfies a negative control."""
    try:
        check(*args)
    except AssertionError as error:
        if error.args != (expected,):
            raise
    else:
        raise AssertionError(("negative control accepted", expected))


EXPECTED_LOCS = (
    (80, 75), (98, 73), (102, 79), (110, 75), (133, 22), (159, 41), (161, 26),
    (172, 26), (200, 109), (201, 60), (204, 41), (225, 50), (231, 105), (233, 49),
    (241, 109), (242, 56), (250, 111), (251, 47), (255, 41), (261, 109), (262, 45),
    (268, 109), (269, 46), (283, 78), (285, 62), (287, 50), (294, 46), (320, 70),
    (336, 26), (340, 26), (344, 105), (345, 41), (347, 105), (350, 38), (351, 41),
    (362, 26), (366, 41), (374, 26), (379, 41), (402, 26), (406, 26), (410, 37),
    (411, 26), (423, 49), (428, 18),
)
EXPECTED_REFS = sorted([*EXPECTED_LOCS, (233, 49)])


def check_refs(tag, slots, refs):
    """The repeated coordinate is significant even when all slots are present."""
    _require(tuple(sorted(slots.values())) == EXPECTED_LOCS, (tag, "slots"))
    _require(all(p in slots for p in refs.values()), (tag, "dangling ref"))
    _require(sorted(slots[p] for p in refs.values()) == EXPECTED_REFS, (tag, "refs"))


def constructor_tail(lines):
    """Match the last two simple AT&T mov stores (§909), without inferring types."""
    stores = [
        line for line in lines
        if re.match(r"mov\w*\s+.*,\s*(?:0x[0-9a-f]+|\d+)?\(%[a-z0-9]+\)$", line)
    ]
    return re.fullmatch(
        r"movb\s+\$0, (?:88|0x58)\((%[a-z0-9]+)\)\nmovl\s+\$0, (?:32|0x20)\(\1\)",
        "\n".join(stores[-2:]),
    ) is not None


def check_load_sites(key, size, outer, inner, cached):
    """Count distinct candidate mov/ldr sites, without identifying their receiver."""
    arm = key.endswith("/arm64")
    if cached:
        counts = (5 if key == "a60/arm64" else 8 if arm else 4, 0)
    else:
        counts = (7 if arm else 3, 2)
    _require((len(outer), len(inner)) == counts, (key, "counts", outer, inner))
    offsets = [int(x, 16) for x in outer + inner]
    _require(len(set(offsets)) == len(offsets), (key, "duplicate site", offsets))
    _require(all(0 <= off < size for off in offsets), (key, "site range", offsets))


def record_queue_access(reads, entry, size, pc, slot, is_read, addr, width):
    """Keep every full pointer read inside next_turn and reject writes at any PC."""
    _require(is_read, ("queue write", pc, addr))
    if entry <= pc < entry + size:
        _require((addr, width) == (slot, 8), ("queue read", pc, addr, width))
        reads.append(pc - entry)


GAME = 1 << 63


def event(m, addr):
    tag = m.rq(addr) - GAME
    _require(tag in (43, 49), ("event tag", tag))
    return (tag,) + unpack(
        "<II" if tag == 43 else "<IB", m.rd(addr + 8, 8 if tag == 43 else 5)
    )


def check_events(m, q, buf, capacity, roster):
    """None marks the unused queue. An empty roster still emits the deadline."""
    expected = [] if roster is None else [
        *((43, pid, sid if alive else 0) for pid, sid, alive in roster),
        (49, 3627, 1),
    ]
    head = capacity - 2
    fields = tuple(m.rq(q + k) for k in (16, 24, 32, 40, 48))
    _require(fields == (0, capacity, buf, head, len(expected)), ("queue", fields))
    got = [event(m, buf + ((head + i) % capacity) * 72) for i in range(len(expected))]
    _require(got == expected, ("events", got, expected))


def check_got_control(rels):
    _require(rels.get(0x9BAC98) == 0x3C2530, "positive GOT control failed")
    _require(0x463DA0 not in rels.values(), "unexpected GOT slot for next_turn")
