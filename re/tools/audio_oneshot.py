#!/usr/bin/env python3
"""Compare the real one-shot callbacks, frame pass and final owner drop with fake Godot handles."""

import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from audio_control_oracle import Audio, DI, DX, RUN, SI, SID, bits, frame, path
from linux_oracle import _require
from audio_player import AudioMachine, eq, node_arg, options, word

SITES = dict(
    effect_info_event=0x4BF090,
    soldier_info_event=0x4BF340,
    entity_removed_event=0x4BF480,
    game_state_event=0x4BEF20,
    process=0x4BFE10,
)
MASK = 0xFFFFFFFF


def mirror(a, binary):
    from audio_legacy_callbacks import CallbackPlayer

    m = CallbackPlayer(a, binary)
    one = m.one_audio
    m.audio = {
        name: one("::graphwar_audio_control::GraphwarAudioControl", ">::" + name) for name in SITES
    }
    m.running = m.running_clock(m.audio["process"])
    m.audio["drop"] = one("::graphwar_audio_control::GraphwarAudioControl", ">::drop_slow")
    m.audio["grow"] = one("::RawVec<gw2_rebuild::graphwar_audio_control::EffectAudioData", ">::grow_one")
    for tail in ("::set_mix_rate", "::set_buffer_length"):
        m.bind("::AudioStreamGenerator>", tail, lambda _: 0)
    return m


def monitor(m):
    """Stub engine methods only. Log queue length and clock ownership at their entry."""
    is_player = isinstance(m, AudioMachine)
    m.rows, m.events, m.playing, m.invalid = [], [], set(), set()
    m.failed = False
    if not is_player:
        m.audio = dict(SITES, drop=m.rq(0x9BA858), grow=m.rq(0x9BBDD0))
        eq(m.audio["drop"], 0x5268D0)

    def record(kind, *args):
        m.events.append((kind, *args, m.rq(m.scene + 16), m.rq(m.tick - 24), m.rq(m.tick - 8)))

    def bind(pc, key, fn):
        m.hook(m.one_audio(*key) if is_player else pc, fn)

    def clone_node(uc):
        if uc.reg_read(DX) == 5 and m.rd(uc.reg_read(SI), 5) == b"clone":
            eq(m.rq(uc.reg_read(DI)), 222)
            record("parent")

    def clone_stream(uc):
        record("mp3", m.rq(uc.reg_read(DI)))
        return 1

    def node(uc):
        value = m.next_player
        m.next_player += 1
        uc.reg_write(DX, value + 100)
        record("new", value)
        return value

    def child(uc):
        eq(m.rq(uc.reg_read(DI)), 222)
        tag, player_id, instance = struct.unpack("<3Q", m.rd(uc.reg_read(SI), 24))
        eq((tag, instance), (0, player_id + 100))
        record("attach", player_id)

    def player(uc):
        return m.rq(uc.reg_read(DI))

    def stream(uc):
        record("stream", player(uc), m.rq(uc.reg_read(SI)))

    def volume(uc):
        record("db", player(uc), bits(uc))

    def valid(uc):
        x = uc.reg_read(DI)
        record("valid", x)
        return int(x not in m.invalid)

    def playing(uc):
        record("playing", player(uc), m.u32(uc.reg_read(DI) + 16), m.rd(uc.reg_read(DI) + 20, 1)[0])
        return int(player(uc) in m.playing)

    def play(uc):
        eq(bits(uc), 0)
        record("play", player(uc))
        if not m.failed:
            m.playing.add(player(uc))
        if player(uc) == 1001:
            m.wr(m.tick + 64, struct.pack("<I", 40))

    if is_player and m.legacy:
        m.hooks[m.node_rtti] = clone_node
    elif is_player:
        for pc, name in m.symbols:
            if name.endswith("::Node>>::check_rtti"):
                m.hooks[pc] = clone_node
    else:
        m.hook_funcs[0x45C630] = lambda u: node_arg(m, u)
        m.hook(0x4068F0, clone_node)
        del m.hook_funcs[0x41D060]
        m.hook(0x406EA0, lambda _: 0)

    def got(p):
        return None if is_player else m.rq(p)

    bind(got(0x9BB2F8), ("::RefCounted>", "::init_ref"), clone_stream)
    bind(0x420840, ("construct_engine_object::<", "::AudioStreamPlayer>"), node)
    bind(got(0x9BB260), ("::Node>", "::add_child_full"), child)
    if is_player:
        m.on_mp3 = lambda player_id, source: record("stream", player_id, source)
    else:
        m.hook(0x3EB8B0, stream)
    bind(got(0x9BC0D0), ("::AudioStreamPlayer>", "::set_volume_db"), volume)
    bind(got(0x9BA8B8), ("::RefCounted>", "::unreference"), lambda u: record("unref", player(u)) or 0)
    bind(got(0x9BAD68), ("::InstanceId>", "::lookup_validity"), valid)
    bind(got(0x9BAD70), ("::Node>", "::queue_free"), lambda u: record("free", player(u)))
    bind(got(0x9BC0F0), ("::AudioStreamPlayer>", "::play_full"), play)
    bind(got(0x9BAD98), ("::AudioStreamPlayer>", "::is_playing"), playing)
    pc = m.audio["grow"]
    m.uc.hook_add(UC_HOOK_CODE, lambda *_: record("grow"), begin=pc, end=pc)


def snapshot(m):
    cap, p, n = struct.unpack("<3Q", m.rd(m.scene, 24))
    _require(n <= cap <= 128, (n, cap))
    items = [struct.unpack("<QQIB", m.rd(i, 21)) for i in range(p, p + n * 24, 24)]
    eq((m.rq(m.tick - 24), m.rq(m.tick - 8)), (1, 0))
    m.rows.append((cap, items, m.events[:]))
    m.events.clear()
    return items


def notify(m, tag, kind=0, at=0):
    p = m.alloc(72)
    word(m, p, (1 << 63) + tag)
    if tag == 44:
        m.wr(p + 28, struct.pack("<IB", at, kind))
    else:
        m.wr(p + 8, bytes([kind]))
    name = {
        14: "entity_removed_event",
        15: "soldier_info_event",
        44: "effect_info_event",
        30: "game_state_event",
    }[tag]
    m.invoke(m.audio[name], m.scene, p)
    return snapshot(m)


def process(m, tick, paused=False, offline=False, failed=False):
    m.failed = failed
    m.wr(m.tick + 64, struct.pack("<I", tick))
    none = m.running if isinstance(m, AudioMachine) else RUN
    m.wr(m.tick + 40, struct.pack("<I", 0 if paused else none))
    word(m, m.client, 0 if offline else m.queue)
    m.invoke(m.audio["process"], m.scene, m.owner)
    if isinstance(m, AudioMachine) and m.legacy:
        m.check_frame(offline)
    word(m, m.client, m.queue)
    return snapshot(m)


def prepare(binary):
    a = Audio()
    # Only the team, function, activation and point events are needed here.
    # Omit the SoldierInfo event so the first audio callback starts with a fresh queue.
    a.send([frame("GameStateInfo", game_state="Setup")] + path(SID, 100)[1:])
    eq((a.rq(a.scene), a.rq(a.scene + 16), a.next_player), (0, 0, 1000))
    machines = [a, mirror(a, binary)] if binary else [a]
    for m in machines:
        monitor(m)
    return machines


def drop(m):
    # A controller with one pending, one playing and one invalid one-shot, plus one humming player.
    root = m.scene - 24
    eq((m.rq(root), m.rq(root + 8), m.rq(m.loader), m.rq(m.pcm)), (1, 6, 8, 2))
    eq((m.rq(m.scene + 16), m.rq(m.scene + 64)), (3, 1))
    for ptr, label in ((root + 8, "weak"), (m.loader, "loader"), (m.pcm, "pcm")):

        def observe(u, access, p, width, value, data):
            eq((width, value), (8, m.rq(p) - 1))
            m.events.append((data, value))

        m.uc.hook_add(UC_HOOK_MEM_WRITE, observe, label, begin=ptr, end=ptr + 7)
    vectors = m.rq(m.scene + 8)
    buf = m.rq(m.pcm + 24)
    eq(m.rq(m.scene + 48), 3)
    allocations = {
        vectors: ("vec", 384, 8),
        m.rq(m.scene + 40) - 4 * 48: ("humm", 212, 16),
        buf: ("samples", 14, 2),
        m.pcm: ("pcm_rc", 40, 8),
    }
    if isinstance(m, AudioMachine):
        m.blocks[m.pcm] = (40, 8)
        m.blocks[buf] = (m.rq(m.pcm + 16) * 2, 2)
        free = m.one("__rustc::__rust_dealloc")
    else:
        free = m.rq(0x9BA5A0)

    def record(u, *_):
        p, n, size = [u.reg_read(r) for r in (DI, SI, DX)]
        allocation = allocations.pop(p)
        eq((n, size), allocation[1:])
        m.events.append(allocation)

    if isinstance(m, AudioMachine):
        old = m.hooks[free]
        m.hooks[free] = lambda u: record(u) or old(u)
    else:
        m.trace(free, record)
    word(m, root, 0)
    owner = m.alloc(8)
    word(m, owner, root)
    m.invoke(m.audio["drop"], owner)
    eq(allocations, {})
    eq((m.rq(root + 8), m.rq(m.loader)), (4, 7))
    return m.events


def exercise(m):
    def last(kind):
        return [x[1] for x in m.rows[-1][2] if x[0] == kind]

    # Start in the middle of a queue with mixed, unordered deadlines. The first
    # stopped item is removed even if a later one is already playing.
    for tag, kind, at in (
        (44, 1, 20),
        (15, 0, 0),
        (14, 0, 0),
        (44, 0, 2),
        (44, 2, 20),
        (44, 3, 19),
        (44, 1, MASK),
        (44, 2, 0x80000000),
        (44, 3, 0),
    ):
        notify(m, tag, kind, at)
    eq([x[0] for x in m.rows], [4] * 4 + [8] * 4 + [16])
    eq(
        [event[1] for _, _, ops in m.rows for event in ops if event[0] == "mp3"],
        [144, 176, 192, 128, 160, 160, 144, 160, 160],
    )
    process(m, 2, offline=True)
    eq(m.rows[-1][2], [])
    # Force both mute flags. Neither excludes the frame pass.
    m.wr(m.scene + 0xD0, b"\1\1")
    # Play changes the backing tick to 40 inside this guest only. Retain still uses 2.
    process(m, 2, paused=True)
    eq(m.u32(m.tick + 64), 40)
    eq([e[3] for e in m.rows[-1][2] if e[0] == "playing"], [0, 1, 0, 0, 0])
    eq(last("play"), [1001])
    eq(last("free"), [1002, 1003, 1008])
    eq(last("playing"), [1001, 1001, 1002, 1003, 1008])
    process(m, 19)
    eq(last("play"), [1005])
    # Rewind after stopping. Future start tick overrides the started bit in retain.
    m.playing.clear()
    process(m, 18)
    eq(last("free"), [1001])
    eq(last("playing"), [1001, 1001])
    process(m, 19)
    eq(last("play"), [])
    eq(last("free"), [1005])
    process(m, 20, failed=True)
    eq([e[3] for e in m.rows[-1][2] if e[0] == "playing"], [0, 1, 0])
    eq(last("play"), [1000])
    eq(last("free"), [1000, 1004])
    eq(last("playing"), [1000, 1000, 1004])
    process(m, 0x7FFFFFFF)
    eq(last("playing"), [])
    process(m, 0x80000000)
    eq(last("play"), [1007])
    process(m, MASK)
    eq(last("play"), [1006])
    process(m, 0)
    eq(last("playing"), [])
    # None of the seven non-Setup callbacks touches the list. Setup clears
    # active as well as future entries. The validity test guards destruction.
    notify(m, 15)
    notify(m, 14)
    m.invalid.add(1107)
    word(m, m.rq(m.scene + 8) + 2 * 24 + 8, 0)
    for state in (0, 2, 3, 4, 5, 6, 7):
        eq(len(notify(m, 30, state)), 4)
        eq(m.rows[-1][2], [])
    eq(notify(m, 30, 1), [])
    eq(last("valid"), [1106, 1107, 1110])
    eq(last("free"), [1006, 1010])
    eq(m.rows[-1][0], 16)
    eq([x[-3] for x in m.rows[-1][2]], [0] * 5)
    # Use the real 24-byte entries. Inject one previously playing stream that
    # never started through the queue to check both predicates independently.
    notify(m, 15)
    notify(m, 14)
    m.playing.add(1011)
    process(m, 22)
    eq(last("play"), [1012])
    eq(last("playing"), [1011, 1012, 1011, 1012])
    m.playing.clear()
    process(m, 101, paused=True)
    eq(last("play"), [1013, 1011])
    eq(last("free"), [1012])
    eq(m.rq(m.scene + 64), 1)
    notify(m, 30, 1)
    eq(last("free"), [1011])
    eq(m.rq(m.scene + 64), 1)
    notify(m, 44, 1, 100)
    notify(m, 44, 0, 110)
    notify(m, 44, 2, 120)
    process(m, 101, paused=True)
    eq(last("play"), [1014])
    eq(m.rq(m.scene + 64), 1)
    m.invalid.add(1116)
    return drop(m)


def macs():
    from macos_closures import direct_calls
    from macos_symbols import images

    module = "graphwarrust::graphwar_audio_control::"
    for arch, img in images().items():
        value = module + "EffectAudioData"
        control = "<" + module + "GraphwarAudioControl>::"

        def calls(pc):
            return [target for _, target in direct_calls(img, pc)]

        new = img.one("<" + value + ">::new")
        grow = img.one("<alloc::raw_vec::RawVec<" + value + ">>::grow_one")
        retain = img.one(
            f"<alloc::vec::Vec<{value}>>::retain::<{control}process_effect_audio::{{closure#0}}>"
        )
        eq(calls(img.one(control + "process")).count(retain), 1)
        for method, n in [
            ("effect_info_event", 4),
            ("soldier_info_event", 1),
            ("entity_removed_event", 1),
        ]:
            calls_to_queue = [pc for pc in calls(img.one(control + method)) if pc in (new, grow)]
            eq(calls_to_queue, [new, grow] * n)
        drops = img.names["core::ptr::drop_glue::<" + value + ">"]
        clear = img.one(control + "game_state_event")
        vector = img.one("core::ptr::drop_glue::<alloc::vec::Vec<" + value + ">>")
        eq(len(drops), 2)
        (match,) = [pc for pc in calls(clear) if pc in drops]
        (other,) = [pc for pc in calls(retain) if pc in drops]
        eq({match, other}, drops)
        eq(calls(vector).count(other), 1)
        eq(calls(match), calls(other))
        owner = img.one(f"<alloc::rc::Rc<core::cell::RefCell<{module}GraphwarAudioControl>>>::drop_slow")
        humm = img.one(
            f"<hashbrown::raw::RawTable<(u32, {module}FunctionAudioData)> as core::ops::drop::Drop>::drop"
        )
        eq(calls(owner)[2:5], [humm, *calls(match)])
        print(
            arch,
            "new/grow/retain/entry drop/owner",
            *(hex(pc) for pc in (new, grow, retain, match, other, owner)),
        )


def validate(m, previous=False):
    dropped = exercise(m)
    for _, _, events in m.rows:
        names = [e[0] for e in events if e[0] != "grow"]
        if "mp3" in names:
            eq(
                names,
                (["mp3"] if previous else ["parent", "mp3", "parent"])
                + ["new", "attach", "stream", "db", "unref"],
            )
    actual = [e[:2] for e in dropped]
    first = [("weak", 5), ("loader", 7), ("valid", 1113), ("free", 1013), ("pcm", 1), ("humm", 212)]
    queue = [
        ("valid", 1114),
        ("free", 1014),
        ("valid", 1115),
        ("free", 1015),
        ("valid", 1116),
        ("vec", 384),
    ]
    streams = [("unref", v) for v in range(128, 193, 16)]
    samples = [("pcm", 0), ("samples", 14), ("pcm_rc", 40)]
    expected = queue + first + samples + streams if previous else first + queue + streams + samples
    eq(actual, expected + [("weak", 4)])
    eq(len(m.rows), 38)
    if isinstance(m, AudioMachine):
        eq(m.blocks, {})
        if m.legacy:
            eq(previous, False)  # Real queue retain checked at every connected frame.
        else:
            eq(
                sum(
                    "::EffectAudioData" in n and (">::retain::" if not previous else ">::retain_mut::") in n
                    for _, n in m.symbols
                ),
                1,
            )
    print("drop", " ".join(f"{key}({n})" for key, n in actual))
    print("rows", len(m.rows), "engine and growth observations", sum(len(x[2]) for x in m.rows))
    return dropped


def main():
    args = options(__doc__, trace=True)
    macs()
    machines = prepare(args.player or args.previous)
    ref = machines[0]
    dropped = validate(ref)
    if len(machines) == 2:
        test = machines[1]
        compared = validate(test, bool(args.previous))
        if not args.previous:
            eq(compared, dropped)
        for (cap, items, events), row in zip(ref.rows, test.rows, strict=True):
            wanted = [ev for ev in events if not (args.previous and ev[0] == "parent")]
            eq(row, (cap, items, wanted))
        print("38 paired callbacks/frames", "old differences confirmed" if args.previous else "matched")
    if args.trace:
        for i, m in enumerate(machines):
            for j, row in enumerate(m.rows):
                print(i, j, row)


if __name__ == "__main__":
    main()
