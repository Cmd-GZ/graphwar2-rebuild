"""Check the audio observers against in-memory name and call substitutions.

Use the same Linux 1.96 source build twice, legacy as --player and v0 as
--typed. The tests only change isolated guest memory and observer metadata.
"""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import argparse
import struct

import audio_resource_paths as audio
import campaign_dispatch as dispatch
from audio_control_oracle import Audio
from audio_legacy_callbacks import CONTROL, EFFECT, ORDER, DI, SP, module_sites
from audio_oneshot import mirror
from gdext_legacy_calls import LegacyCalls


@contextmanager
def rejected(label, expected):
    try:
        yield
    except AssertionError as e:
        if expected not in str(e):
            raise
        print("rejected", label)
        return
    raise AssertionError(("wrongly accepted", label))


@contextmanager
def redirect(vm, edges, new):
    """Change direct call operands in the isolated guest only."""
    assert edges
    saved = {}
    try:
        for pc, end, target in edges:
            code = vm.rd(pc, end - pc)
            assert code == b"\xe8" + struct.pack("<i", target - end)
            saved[pc] = code
            vm.wr(pc + 1, struct.pack("<i", new - end))
        yield
    finally:
        for pc, code in saved.items():
            vm.wr(pc, code)


def resource_loads(path):
    vm = audio.Machine(path)
    resolve = audio.linux_player_sites
    ctor, mp3, wav = resolve(vm)
    graph = LegacyCalls(vm)
    load = "godot_core::tools::save_load::load"
    (other,) = set(vm.sites(load)) - {mp3}
    impl, scene = [graph.called(pc, load + "_impl") for pc in (mp3, other)]
    cast, wrong = [graph.called(pc, "::Gd<T>::owned_cast") for pc in (impl, scene)]
    assert graph.class_id(cast) == "AudioStreamMp3"
    assert graph.class_id(wrong) == "PackedScene"
    print("resolved", *(hex(x) for x in (ctor, mp3, wav, impl, cast, other, scene, wrong)))
    rows = list(reversed(vm.symbols))
    with patch.object(vm, "symbols", rows):
        assert resolve(vm) == (ctor, mp3, wav)
    owner = "gw2_rebuild::graphwar_audio_control::GraphwarAudioControl"
    legacy = owner + "::new"
    for case, names in (
        ("duplicate legacy constructor", rows + [(other, legacy)]),
        ("mixed constructor names", rows + [(ctor, f"<{owner}>::new")]),
        ("wrong owner", [(pc, "other::" + n if n == legacy else n) for pc, n in rows]),
    ):
        with patch.object(vm, "symbols", names), rejected(case, "missing or ambiguous audio constructor"):
            resolve(vm)

    edges = list(dispatch.calls(vm, ctor))[:6]
    assert [t for _, _, t in edges] == [mp3] * 5 + [wav]
    with redirect(vm, edges[:1], other), rejected("one PackedScene load", load):
        resolve(vm)
    with redirect(vm, edges[:5], other), rejected("all PackedScene loads", "wrong audio class"):
        resolve(vm)
    casts = [s for s in dispatch.calls(vm, impl) if s[2] == cast]
    with redirect(vm, casts, wrong), rejected("PackedScene cast only", "wrong audio class"):
        resolve(vm)
    # Keep the two named conversions, exchanging the &str and &String targets.
    tail = " as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg"
    a, b = "<&str" + tail, "<&alloc::string::String" + tail
    swap = {a: b, b: a}
    with (
        patch.object(vm, "symbols", [(pc, swap.get(n, n)) for pc, n in rows]),
        rejected("wrong conversion", "wrong path type"),
    ):
        resolve(vm)
    with redirect(vm, edges[5:], scene), rejected("wrong sixth call", "sixth call"):
        audio.trace("sixth call", vm, *resolve(vm), [], vm.STACK_BASE + vm.STACK_SIZE - 0x2008)
    assert resolve(vm) == (ctor, mp3, wav)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--typed", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    from player_machine import rustc_196

    if not (rustc_196(args.typed) and rustc_196(args.player)):
        parser.error("use the two rustc 1.96 Linux builds")
    resource_loads(args.player)
    a = Audio()
    m = mirror(a, args.player)
    assert m.legacy
    p = m.audio["process"]
    e = LegacyCalls(m)
    fm, tick = [target for _, target in m.getters[:2]]
    mp3 = e.called(m.one(EFFECT + "::new"), "::AudioStreamPlayer::set_stream")
    gen = e.called(p, "::AudioStreamPlayer::set_stream")
    retain = e.called(p, "alloc::vec::Vec<T,A>::retain")
    print("process, FM, clock, MP3, generator, retain, grow, drop, Node, new, cast")
    print(*map(hex, (p, fm, tick, mp3, gen, retain, m.grow_pc, m.drop_pc, m.node_rtti, m.create, m.cast)))
    with patch.object(m, "symbols", list(reversed(m.symbols))):
        assert module_sites(m, p) == m.getters
    print("accepted reversed symbols")
    before = dispatch.calls

    def substitute(swap):
        def change(vm, caller):
            for start, after, target in before(vm, caller):
                yield start, after, swap.get(target, target)

        return patch.object(dispatch, "calls", change)

    with substitute({fm: tick, tick: fm}), rejected("swapped typed owners", "GraphwarTickHandler"):
        module_sites(m, p)
    with substitute({tick: fm}), rejected("aliased clock", "(1, 2)"):
        module_sites(m, p)
    with substitute({gen: mp3, mp3: gen}), rejected("swapped streams", "AudioStreamGenerator"):
        mirror(a, args.player)
    with substitute({retain: None}), rejected("missing queue retain", "Vec<T,A>::retain"):
        mirror(a, args.player)
    with substitute({m.drop_pc: None}), rejected("missing drop", "ambiguous audio controller drop"):
        mirror(a, args.player)
    with patch.object(m, "symbols", [*m.symbols, (p, "<" + CONTROL + ">::process")]):
        with rejected("mixed process names", "mixed audio symbols"):
            m.bind_audio()
    stack = m.alloc(8)
    m.wr(stack, m.getters[0][0].to_bytes(8, "little"))
    u = SimpleNamespace(reg_read={SP: stack, DI: m.registry + 16}.get)
    with rejected("wrong module receiver", str(m.registry + 24)):
        m.lookup(u, fm)
    m.frame = ORDER.copy()
    with rejected("missing retain at runtime", "retain"):
        m.check_frame(False)
    v = mirror(a, args.typed)
    assert not v.legacy
    typed = [s for s in v.symbols if "::get_module::<" not in s[1]]
    with patch.object(v, "symbols", typed), rejected("missing v0 generics", "::GraphwarFunctionManager>"):
        v.one_audio("::get_module::<", "::GraphwarFunctionManager>")
    print("PASS 8 resource and 9 callback controls")


if __name__ == "__main__":
    main()
