"""Resolve Rust 1.96 legacy inputs by actual client ownership and call sites."""

import re
from itertools import pairwise

from capstone.x86_const import (
    X86_OP_IMM,
    X86_OP_MEM,
    X86_OP_REG,
    X86_REG_RIP,
    X86_REG_RCX,
    X86_REG_R8D,
)
from campaign_dispatch import callsite, function_insns
from gdext_legacy_calls import LegacyCalls
from history_recording_pair import REGISTRY, arm_owner
from input_signal_lifetime import Player
from legacy_bot_sites import Launch, Send, BOT_OLD, TURN
from legacy_room import called
from linux_oracle import _require as check
from player_machine import Machine, TCP_HANDLER
from room_recorder_pair import RecorderSymbols

LOCAL = "::get_module::<" + arm_owner("GraphwarLocalPlayerManager") + ">"
RAW = "godot_core::obj::raw_gd::RawGd<T>::check_rtti"
OWNER = arm_owner("GraphwarFunctionInput")
ROOT = arm_owner("GraphwarRootNode")
PROCESS = (
    "<"
    + OWNER
    + " as godot_core::gen::classes::line_edit::re_export::ILineEdit>::process"
)
READY = "<" + ROOT + " as godot_core::gen::classes::node::re_export::INode>::ready"


def callbacks(m):
    """Two ready closures call button_pressed. Only one is stored next to edit."""
    candidates = set(m.sites(READY + "::{{closure}}"))
    found = {}
    for load, store in pairwise(function_insns(m, m.one(READY))):
        if load.mnemonic != "lea" or store.mnemonic != "mov":
            continue
        reg, arg = load.operands
        dst, src = store.operands
        if (
            arg.type == X86_OP_MEM
            and arg.mem.base == X86_REG_RIP
            and dst.type == X86_OP_MEM
            and dst.mem.disp in (0x60, 0x70)
            and dst.size == 8
            and not dst.mem.index
            and src.type == X86_OP_REG
            and src.reg == reg.reg
        ):
            vt = load.address + load.size + arg.mem.disp
            target = m.relative_slots.get(vt + 32)
            if target in candidates:
                check(
                    found.setdefault(dst.mem.disp, target) == target,
                    "ambiguous input closure",
                )
    check(
        set(found) == {0x60, 0x70} and len(set(found.values())) == 2,
        "legacy input closures",
    )
    for i, (off, role) in enumerate(
        (
            (0x60, arm_owner("GraphwarGameClient") + "::update_function"),
            (0x70, arm_owner("GraphwarBackend") + "::button_pressed"),
        )
    ):
        called(m, found[off], role, 1)
        yield found[off], f"{READY}::{{closure#{i}}}"


def nodes(m, graph, root, update):
    """The root lookup is a tail call. The other two are calls in force_update_cb."""
    lookup = graph.matching("::GraphwarNodes::get_node_by_name")
    result = {}
    for pc in (root, update):
        name = length = None
        for inst in function_insns(m, pc):
            if (
                inst.mnemonic == "lea"
                and inst.operands[0].reg == X86_REG_RCX
                and inst.operands[1].mem.base == X86_REG_RIP
            ):
                name = inst.address + inst.size + inst.disp
            if (
                inst.mnemonic == "mov"
                and inst.operands[0].reg == X86_REG_R8D
                and inst.operands[1].type == X86_OP_IMM
            ):
                length = inst.operands[1].imm
            if inst.mnemonic not in ("call", "jmp"):
                continue
            if inst.operands[0].type == X86_OP_IMM and inst.operands[0].imm in lookup:
                check(name and length and 0 < length <= 32, "missing node key")
                key = m.rd(name, length)
                check(key not in result, "duplicate node key")
                result[key] = inst.operands[0].imm
            name = length = None
    check(
        len(set(result.values())) == 3
        and set(result) == {b"GraphwarRootNode", b"OffsetLabel", b"FxTextureButton"},
        "input node keys",
    )
    return result


def input_sites(m):
    """Give the existing input hooks local aliases for verified specializations."""
    g = LegacyCalls(m)
    proc = m.one(PROCESS)
    update = m.one(OWNER + "::force_update_cb")
    root = m.one(OWNER + "::root_node")
    font = m.one(OWNER + "::update_sizes")
    # Invoke the actual getters, then release only the extra probe references.
    registry = m.rq(m.modules)
    local = []
    check(m.rq(registry + 16) == 0, "registry borrowed before process lookup")
    getters = g.hits(proc, REGISTRY + "::get_module")
    check(len(getters) == len(set(getters)) == 7, "input process getters")
    for pc in getters:
        rc = m.invoke(pc, registry + 24)
        check(
            m.rq(registry + 16) == 0 and rc in m.owners and m.rq(rc) == 2,
            "process lookup",
        )
        if m.owners[rc] == "GraphwarLocalPlayerManager":
            local.append(pc)
        m.wq(rc, 1)
    check(len(local) == 1, "legacy local player")
    yield local[0], LOCAL
    yield from callbacks(m)

    # connect and disconnect in this build take the container directly.
    a, b = [
        g.called(
            m.one(arm_owner("GraphwarGameClient") + "::" + method),
            REGISTRY + "::get_module",
        )
        for method in ("connect", "disconnect")
    ]
    check(a == b, "TCP registry")
    yield a, "<" + REGISTRY + ">::get_module::<" + TCP_HANDLER + ">"
    # The shared hook checks the actual class, method, hash and argument key.
    control = g.called(font, "::Control::add_theme_font_size_override")
    yield (
        g.called(control, ">::rustc_entry"),
        (
            "<hashbrown::map::HashMap<godot_ffi::extras::lazy_keys::ClassMethodKey, "
            "godot_ffi::toolbox::ClassMethodBind, std::hash::random::RandomState>>::rustc_entry"
        ),
    )

    classes = "godot_core::gen::classes::"
    line = classes + "line_edit::re_export::LineEdit"
    label = classes + "label::re_export::Label"
    lookup = nodes(m, g, root, update)
    for key, cls in (
        (b"GraphwarRootNode", ROOT),
        (b"OffsetLabel", label),
        (b"FxTextureButton", classes + "button::re_export::Button"),
    ):
        yield lookup[key], "::GraphwarNodes>::get_node_by_name::<" + cls + ">"
    bind = g.called(proc, "::RawGd<T>::bind", 2)
    check(bind == g.called(update, "::RawGd<T>::bind"), "root bind")
    yield bind, "::RawGd<" + ROOT + ">>::bind"
    weak = g.called(root, "::Gd<T>::from_obj_sys_weak")
    check(weak == g.called(font, "::Gd<T>::from_obj_sys_weak", 3), "line weak")
    yield weak, "::line_edit::re_export::LineEdit>>::from_obj_sys_weak"
    owned = g.called(root, "::Gd<T>::owned_cast")
    check(
        g.class_id(owned) == "Node"
        and owned == g.called(update, "::Gd<T>::owned_cast", 2),
        "input cast",
    )
    yield (
        owned,
        "::line_edit::re_export::LineEdit>>::owned_cast::<"
        + classes
        + "node::re_export::Node>",
    )
    rtti = set(g.hits(update, RAW))
    check(
        len(rtti) == 2 and {g.class_id(pc) for pc in rtti} == {"Label", "LineEdit"},
        "input RTTI classes",
    )
    for pc in sorted(rtti):
        cls = label if g.class_id(pc) == "Label" else line
        yield pc, f"<godot_core::obj::raw_gd::RawGd<{cls}>>::check_rtti"
    yield (
        g.called(font, "::WithBaseField::base_mut"),
        "::GraphwarFunctionInput as godot_core::obj::traits::WithBaseField>::base_mut",
    )
    # The two Label.set_text ABIs differ. Identify them by their AsArg callees.
    for caller, method, string, kinds in (
        (proc, "LineEdit::set_text", "gstring::GString", {"&str"}),
        (
            update,
            "Label::set_text",
            "gstring::GString",
            {"&str", "&alloc::string::String"},
        ),
        (proc, "Object::call_deferred", "string_name::StringName", {"&str"}),
    ):
        hits = set(g.hits(caller, "::" + method))
        suffix = "AsArg<godot_core::builtin::strings::" + string + ">>::into_arg"
        actual = {g.called(dst, suffix): dst for dst in hits}
        check(len(actual) == len(hits) == len(kinds), ("input argument shapes", method))
        for kind in sorted(kinds):
            arg = m.one(f"<{kind} as godot_core::meta::args::as_arg::{suffix}")
            check(arg in actual, ("input argument", method, kind))
            yield actual[arg], "::" + method.replace("::", ">::") + f"::<{kind}>"


class CutPlayer(RecorderSymbols, Player):
    """Preserve the 22-module client and the original player input callbacks."""

    input_bound = False

    def pick(self, key):
        if not self.legacy:
            return super().pick(key)
        # Player asks for the local getter just after moving its client.
        if key == LOCAL and not self.input_bound:
            aliases = list(input_sites(self))
            keys = tuple(a for _, a in aliases)
            check(
                len(keys) == len(set(keys))
                and not any(name.endswith(keys) for _, name in self.symbols),
                "mixed input symbols",
            )
            self.symbols = self.symbols + aliases
            self.input_bound = True
        if not self.input_bound:
            return super().pick(key)
        # Match inherent methods exactly. A serde trait also ends in GraphwarEvent>::deserialize.
        direct = re.fullmatch(r"::([A-Za-z]+)>::([a-zA-Z_:]+)", key)
        if direct:
            cls, method = direct.groups()
            if cls.startswith("Graphwar"):
                return self.one(arm_owner(cls) + "::" + method)
            key = f"::{cls}::{method}"
        return Machine.pick(self, key)

    def registered_module(self, module, client=None):
        rc = Machine.registered_module(self, module, client)
        if self.legacy:
            check(
                self.owners[rc - 24] == "GraphwarClientConnectionHandler",
                "TCP registry type",
            )
        return rc

    def base_guard_drop(self, method):
        if not self.legacy:
            return super().base_guard_drop(method)
        return called(
            self,
            method,
            "<godot_cell::guards::InaccessibleGuard<T> as core::ops::drop::Drop>::drop",
            2,
        )


def legacy_bot(m):
    """Trace the actual unbounded try_recv call alongside the verified Sender."""
    tick = m.one(BOT_OLD + "handle_tick")
    body = m.one(BOT_OLD + "computer_function_thread")
    launch = Launch(m, m.one(TURN), body)
    join = called(m, tick, "std::thread::lifecycle::JoinInner<T>::join", 1)
    receive = called(m, tick, "std::sync::mpmc::list::Channel<T>::try_recv", 1)
    return launch, Send(m, body), [join], callsite(m, tick, receive)[0]
