"""Find the replay browser's generic call targets on the Rust 1.96 legacy player."""

from functools import cache

from campaign_dispatch import calls
from campaign_join import function_insns
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from linux_oracle import _require as check
from player_machine import rustc_196


SCREEN = "gw2_rebuild::graphwar_replay_control::GraphwarReplayScreenControl::"
RTTI = "::RawGd<T>::check_rtti"
LOOKUP = "::GraphwarNodes::get_node_by_name_rec"
CAST = "::Gd<T>::owned_cast"
CLASS = " as godot_core::obj::traits::GodotClass>::class_id"


class LegacyReplay:
    def __init__(self, m, *, row):
        check(rustc_196(m.binary_file), "unverified legacy replay compiler")
        excluded = (
            "::GraphwarReplayScreenControl>::new",
            "::GraphwarVideoWriter>::new",
            "::GraphwarVideoWriter::new",
        )
        check(not any(n.endswith(excluded) for _, n in m.symbols), "mixed or video replay player")

        @cache
        def targets(pc):
            return [t for _, _, t in calls(m, pc)]

        @cache
        def matching(end):
            return {p for p, n in m.symbols if n.endswith(end)}

        def hits(pc, end):
            return [t for t in targets(pc) if t in matching(end)]

        def called(pc, end, count=1):
            sites = hits(pc, end)
            check(len(sites) == count and len(set(sites)) == 1, (hex(pc), end, sites))
            return sites[0]

        def class_id(pc, count=1):
            target = called(pc, CLASS, count)
            (owner,) = {
                n.removesuffix(CLASS).split("::")[-1]
                for p, n in m.symbols
                if p == target and n.endswith(CLASS)
            }
            return owner

        # Old FromGodot has no concrete type in its symbol. Check both
        # RawGd's class calls and the actual lookup's RTTI before hooking it.
        self.cyclic = called(m.one(SCREEN + "new"), "::Rc<T,A>::new_cyclic_in")
        self.lookup = called(self.cyclic, LOOKUP)
        self.node = called(self.cyclic, RTTI, 2)
        check(class_id(self.node) == "Node" and called(self.lookup, RTTI, 3) == self.node, "Node RTTI")
        vbox = called(self.lookup, CAST)
        check(class_id(vbox) == "VBoxContainer", "replay container")
        convert = called(self.lookup, "::FromGodot::from_variant")
        ffi = " as godot_core::meta::traits::GodotFfiVariant>::ffi_from_variant"
        raw = called(convert, "::RawGd<T>" + ffi)
        dynamic = called(vbox, "::RawGd<T>::is_dynamic_class")
        check(class_id(raw, 2) == "Node" and called(dynamic, RTTI) == self.node, "Node conversion")
        self.methods = {"::Node>" + ffi: raw, "::Node>>::is_dynamic_class": dynamic}
        if not row:
            return

        process = m.one(SCREEN + "process")
        control = called(process, CAST, 9)
        check(class_id(control) == "Node" and class_id(called(control, RTTI)) == "Control", "row upcast")
        self.methods.update(
            {
                "::Control>>::owned_cast": control,
                "::Object>::call": called(process, "::Object::call"),
                "::GraphwarButton>>::bind_mut": called(process, "::RawGd<T>::bind_mut"),
                "::save_load::load_impl": called(process, "::save_load::load_impl"),
                "::PackedScene>::instantiate_as": called(process, "::PackedScene>::instantiate_as"),
                "::Label>::set_text": called(process, "::Label::set_text", 2),
                "::Button>::set_text": called(process, "::Button::set_text"),
                "::Button>::set_button_icon": called(process, "::Button::set_button_icon", 4),
            }
        )
        check(class_id(self.methods["::save_load::load_impl"], 4) == "PackedScene", "row scene")
        check(class_id(self.methods["::PackedScene>::instantiate_as"]) == "Control", "row instance")
        # Reaching a setter called set_text alone would also admit &GString.
        arg = m.one(
            "<&alloc::string::String as godot_core::meta::args::as_arg::AsArg<"
            "godot_core::builtin::strings::gstring::GString>>::into_arg"
        )
        for ty in ("Label", "Button"):
            setter = self.methods[f"::{ty}>::set_text"]
            check(targets(setter).count(arg) == 1, (ty, "expected &String setter"))
        self.insert = called(process, "::HashMap<K,V,S,A>::insert")
        clone = called(process, "::RawGd<T> as core::clone::Clone>::clone", 4)
        self.rtti = {t: class_id(t) for t in set(hits(process, RTTI) + hits(clone, RTTI))}
        check(
            sorted(self.rtti.values())
            == ["Button", "Control", "Label", "PackedScene", "RefCounted", "Texture2D", "VBoxContainer"],
            "row RTTI",
        )

        # GraphwarButton::class_id is inlined in both cast and bind paths.
        (slot,) = matching("::GraphwarButton" + CLASS + "::CLASS_ID")

        def button_id(pc):
            loads = [
                i
                for i in function_insns(m, pc)
                if i.mnemonic == "mov"
                and (op := i.operands[1]).type == X86_OP_MEM
                and op.size == 4
                and op.mem.base == X86_REG_RIP
                and i.address + i.size + op.mem.disp == slot
            ]
            check(len(loads) == 1, "GraphwarButton class")
            return "GraphwarButton"

        button_id(called(self.methods["::GraphwarButton>>::bind_mut"], RTTI))
        children = hits(process, LOOKUP)
        self.children = {}
        for pc in set(children):
            cast = called(pc, CAST)
            name = class_id(cast) if hits(cast, CLASS) else button_id(cast)
            check(name not in self.children, ("duplicate child lookup", name))
            self.children[name] = pc

        # Distinguish mode hashes by their child lookup intervals. Function
        # and Turn may share an entry. Skip the hash before the first child.
        order = ["GraphwarButton"] + ["Label"] * 2 + ["Button"] * 5
        check(children == [self.children.get(n) for n in order], "row lookup order")
        hashes = matching("::BuildHasher::hash_one")
        index, positions = 0, []
        for target in targets(process):
            if target in children:
                index += 1
            elif target in hashes:
                positions.append((index, target))
        check([i for i, _ in positions] == [0, 4, 5, 6, 7], "row hash positions")
        self.modes = [t for _, t in positions[1:]]
