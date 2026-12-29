"""Resolve erased audio callbacks on unstripped rustc 1.96 Linux players."""

from unicorn import UC_HOOK_CODE

from audio_player import Audio, AudioMachine, DI, DX, SI, eq, node_arg, word
from gdext_legacy_calls import LegacyCalls
from linux_oracle import _require as check
from player_machine import SP

PREFIX = "gw2_rebuild::graphwar_audio_control::"
CONTROL = PREFIX + "GraphwarAudioControl"
EFFECT = PREFIX + "EffectAudioData"
FM, CLOCK = "GraphwarFunctionManager", "GraphwarTickHandler"
ORDER = [FM, CLOCK, FM, CLOCK, CLOCK]
RTTI = "godot_core::obj::raw_gd::RawGd<T>::check_rtti"
CAST = "godot_core::obj::raw_gd::RawGd<T>::owned_cast"


def module_sites(m, process):
    # Do not invoke player getters against the original's copied TypeId table.
    # An independent player client gives us the actual registered Rc types.
    from campaign_dispatch import calls
    from history_recording_pair import LinuxRoom, REGISTRY

    room = LinuxRoom(m.binary_file)
    room.open_client()
    owners = room.legacy_module_types()
    registry = room.rq(room.modules)
    getter = REGISTRY + "::get_module"
    eq(room.sites(getter), m.sites(getter))
    getters = set(m.sites(getter))
    sites = [(end, pc) for _, end, pc in calls(m, process) if pc in getters]
    by_pc = {}
    for pc in {target for _, target in sites}:
        rc = room.invoke(pc, registry + 24)
        eq(room.rq(registry + 16), 0)
        check(rc in owners and room.rq(rc) == 2, "audio getter must return an Rc clone")
        by_pc[pc] = owners[rc]
        word(room, rc, 1)
    eq(len(by_pc), 2)
    eq([by_pc[pc] for _, pc in sites], ORDER)
    return sites


class CallbackPlayer(AudioMachine):
    def bind_audio(self):
        self.legacy = any(n == CONTROL + "::process" for _, n in self.symbols)
        if not self.legacy:
            return super().bind_audio()
        edges = LegacyCalls(self)
        check(not edges.matching(CONTROL + ">::process"), "mixed audio symbols")
        check(not any("::get_module::<" in n for _, n in self.symbols), "mixed getter symbols")
        process = self.one(CONTROL + "::process")
        self.getters = module_sites(self, process)
        self.frame, self.now = [], None
        self.registry = self.rq(self.client + 64)
        for pc in {pc for _, pc in self.getters}:
            self.hook(pc, lambda u, pc=pc: self.lookup(u, pc))

        # Require the real no-fade query, then observe the real Vec::retain.
        query = edges.called(process, "::GraphwarFunctionManager::get_active_functions_on_tick_no_fade")
        retain = edges.called(process, "alloc::vec::Vec<T,A>::retain")
        edges.called(retain, f"core::ptr::drop_in_place<{EFFECT}>")
        for pc, fn in ((query, self.query), (retain, self.retain)):
            self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

        # The constructor also releases its loader. Only the controller's
        # cleanup drops both the typed queue and the controller's weak ref.
        ctor = self.one(CONTROL + "::new")
        drops = edges.hits(ctor, "alloc::rc::Rc<T,A>::drop_slow")
        queue = f"core::ptr::drop_in_place<alloc::vec::Vec<{EFFECT}>>"
        weak = (
            f"core::ptr::drop_in_place<alloc::rc::Weak<core::cell::RefCell<{CONTROL}>,"
            "&alloc::alloc::Global>>"
        )
        owners = [pc for pc in drops if edges.hits(pc, queue) and edges.hits(pc, weak)]
        check(len(owners) == 1, ("ambiguous audio controller drop", owners))
        self.drop_pc = owners[0]

        effect = self.one(EFFECT + "::new")
        handlers = [
            self.one(CONTROL + "::" + tag + "_event")
            for tag in ("effect_info", "soldier_info", "entity_removed")
        ]
        grow = "alloc::raw_vec::RawVec<T,A>::grow_one"
        (self.grow_pc,) = {edges.called(pc, grow) for pc in handlers}
        for pc in handlers:
            eq(edges.called(pc, EFFECT + "::new"), effect)
        (self.node_rtti,) = {edges.called(pc, RTTI) for pc in handlers}
        eq(edges.class_id(self.node_rtti), "Node")
        check(self.node_rtti in edges.hits(effect, RTTI), "audio parent RTTI")
        rtti = set(edges.hits(process, RTTI) + edges.hits(effect, RTTI))

        def common(suffix):
            target = edges.called(effect, suffix)
            eq(edges.called(process, suffix), target)
            return target

        def owned(wrapper, source, dest):
            cast = edges.called(wrapper, CAST)
            eq(edges.class_id(cast), dest)
            raw = edges.called(cast, RTTI, 2)
            eq(edges.class_id(raw), source)
            rtti.add(raw)

        self.create = common("godot_core::classes::class_runtime::construct_engine_object")
        eq(edges.class_id(self.create), "AudioStreamPlayer")
        upcast = common("AsArg<godot_core::obj::gd::Gd<Base>>>::into_arg")
        owned(upcast, "AudioStreamPlayer", "Node")
        self.hook(upcast, lambda u: node_arg(self, u))
        self.bind("::AudioStreamGenerator as ", "::__godot_default", lambda u: Audio.handle(self, u))
        self.cast = edges.called(process, "godot_core::obj::gd::Gd<T>::cast")
        owned(self.cast, "AudioStreamPlayback", "AudioStreamGeneratorPlayback")

        self.on_mp3 = lambda player, stream: None
        for caller, kind in ((effect, "AudioStreamMp3"), (process, "AudioStreamGenerator")):
            setter = edges.called(caller, "::AudioStreamPlayer::set_stream")
            convert = edges.called(
                setter, "AsArg<core::option::Option<godot_core::obj::gd::Gd<Base>>>>::into_arg"
            )
            owned(convert, kind, "AudioStream")
            self.hook(setter, lambda u, kind=kind: self.stream(u, kind))

        eq(
            {edges.class_id(pc) for pc in rtti},
            {
                "Node",
                "RefCounted",
                "AudioStreamPlayer",
                "AudioStreamMp3",
                "AudioStreamPlayback",
                "AudioStreamGenerator",
                "AudioStreamGeneratorPlayback",
            },
        )
        for pc in rtti:
            self.hook(pc, lambda _: 0)

    def stream(self, u, kind):
        player, arg = u.reg_read(DI), u.reg_read(SI)
        eq(self.rq(player + 8), self.rq(player) + 100)
        if kind == "AudioStreamMp3":
            self.on_mp3(self.rq(player), self.rq(arg))
        else:
            eq((self.rq(arg), self.rq(arg + 8)), (44, 55))

    def lookup(self, u, pc):
        i = len(self.frame)
        check(i < len(self.getters), "extra audio getter call")
        eq((self.rq(u.reg_read(SP)), pc), self.getters[i])
        eq((u.reg_read(DI), self.rq(self.registry + 16)), (self.registry + 24, 1))
        self.frame.append(ORDER[i])
        return self.clone((self.fm if ORDER[i] == FM else self.tick) - 24)

    def query(self, u, *_):
        eq(self.now, None)
        eq(self.frame, ORDER[:2])
        eq((u.reg_read(SI), u.reg_read(DX) & 0xFFFFFFFF), (self.fm, self.u32(self.tick + 64)))
        self.now = self.u32(self.tick + 64)

    def retain(self, u, *_):
        eq(self.frame, ORDER)
        eq((u.reg_read(DI), self.u32(u.reg_read(SI))), (self.scene, self.now))
        self.frame.append("retain")

    def check_frame(self, offline):
        eq(self.frame, [] if offline else ORDER + ["retain"])
        eq(self.rq(self.registry + 16), 0)
        self.frame.clear()
        self.now = None

    def one_audio(self, fragment, suffix):
        if self.legacy:
            if fragment == "::graphwar_audio_control::GraphwarAudioControl":
                if suffix == ">::drop_slow":
                    return self.drop_pc
                return self.one(CONTROL + suffix.removeprefix(">"))
            if (fragment, suffix) == ("::RawVec<" + EFFECT, ">::grow_one"):
                return self.grow_pc
            if (fragment, suffix) == ("construct_engine_object::<", "::AudioStreamPlayer>"):
                return self.create
            if (fragment, suffix) == (
                "::AudioStreamPlayback>>::cast::<",
                "::AudioStreamGeneratorPlayback>",
            ):
                return self.cast
            if fragment in (
                "::RefCounted>",
                "::Node>",
                "::InstanceId>",
                "::AudioStreamPlayer>",
                "::AudioStreamGenerator>",
                "::AudioStreamGeneratorPlayback>",
            ):
                return self.pick(fragment[:-1] + suffix)
        return super().one_audio(fragment, suffix)
