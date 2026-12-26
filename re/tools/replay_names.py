"""2.0.60 replay list ownership and direct calls in the two Mac slices."""

import re
from collections import defaultdict

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from macos_symbols import Mach, slices


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_symbols():
    images = slices()
    require(set(images) == {"x86_64", "arm64"}, list(images))
    for cpu, data in images.items():
        m = Mach(
            cpu,
            data,
            extra_crates=(b"godot", b"hashbrown", b"flate2", b"alloc", b"miniz_oxide", b"serde"),
        )
        by_pc = defaultdict(set)
        for name, addresses in m.names.items():
            for a in addresses:
                by_pc[a].add(
                    re.sub(
                        r"godot_core::|gen::classes::[a-z0-9_]+::re_export::|obj::gd::|obj::raw_gd::|graphwarrust::|graphwar_replay_control::|graphwar_replay_reader::",
                        "",
                        name,
                    )
                )
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if cpu == "arm64" else Cs(CS_ARCH_X86, CS_MODE_64)

        def addr(name):
            (a,) = [pc for pc, names in by_pc.items() if name in names]
            return a

        def method(name):
            return addr("<GraphwarReplayScreenControl>::" + name)

        def expect(a, targets):
            by_target = defaultdict(list)
            for pc, _, op, arg in md.disasm_lite(m.span(a), a):
                if op in ("call", "bl") and re.fullmatch(r"#?0x[0-9a-f]+", arg):
                    by_target[int(arg.lstrip("#"), 16)].append(pc)
            for name, count in targets.items():
                (t,) = [x for x in by_target if name in by_pc.get(x, set())]
                calls = by_target.get(t, [])
                require(len(calls) == count, (cpu, hex(a), name, count, calls))
                print(cpu, hex(a), ",".join(hex(pc) for pc in calls), "->", hex(t), name)

        cyclic = "<alloc::rc::Rc<core::cell::RefCell<GraphwarReplayScreenControl>>>::new_cyclic_in::<<GraphwarReplayScreenControl>::new::{closure#0}>"
        rec = "<graphwar_nodes::GraphwarNodes>::get_node_by_name_rec::<"
        expect(method("new"), {cyclic: 1})
        expect(addr(cyclic), {"<RawGd<Node>>::check_rtti": 2, rec + "VBoxContainer>": 1})
        expect(method("update"), {"<RawGd<Control>>::check_rtti": 1, "<Node>::queue_free": 1})
        expect(
            method("process"),
            {
                "tools::save_load::load::<PackedScene, &str>": 1,
                "<PackedScene>::instantiate_as::<Control>": 1,
                "<RawGd<VBoxContainer>>::check_rtti": 1,
                "<Gd<Control>>::owned_cast::<Node>": 9,
                "<hashbrown::map::HashMap<alloc::string::String, Gd<Control>, std::hash::random::RandomState>>::insert": 1,
                rec + "graphwar_button::GraphwarButton>": 1,
                rec + "Label>": 2,
                rec + "Button>": 5,
                "<RefCounted>::unreference": 5,
            },
        )
        addr("<GraphwarReplayScreenControl>::update_replay_list::{closure#0}")
        # Includes cleanup paths. Physical order does not imply execution order.
        expect(
            addr("<GraphwarReplayReader>::load_game"),
            {
                "<FileAccess>::get_buffer": 1,
                "<FileAccess>::open::<&alloc::string::String>": 1,
                "<RefCounted>::unreference": 1,
                "<flate2::gz::bufread::GzDecoder<flate2::bufreader::BufReader<&[u8]>>>::new": 1,
                "<u8 as builtin::collections::packed_array_element::PackedElement>::ffi_destroy": 2,
                "core::ptr::drop_glue::<flate2::gz::read::GzDecoder<&[u8]>>": 2,
                "serde_json::de::from_trait::<serde_json::read::StrRead, graphwar_game_recorder::EventInfo>": 1,
                "std::io::append_to_string::<std::io::default_read_to_string<flate2::gz::read::GzDecoder<&[u8]>>::{closure#0}>": 1,
            },
        )


if __name__ == "__main__":
    check_symbols()
