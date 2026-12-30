"""Recover the erased 1.96 Linux bot specializations from their actual callers."""

from collections import Counter
from hashlib import sha256
from struct import pack

from capstone.x86_const import X86_OP_MEM, X86_REG_RIP

from bot_worker_entropy import AI, BOT, JOIN, Symbols
from campaign_dispatch import calls, callsite, function_insns
from history_recording_pair import RoomSymbols, arm_owner
from legacy_room import CONTAINER, RequestRoom, called
from linux_oracle import _require as check
from player_machine import BotLaunch, BotResultSend, rustc_196

BOT_OLD = arm_owner("GraphwarComputerPlayerManager") + "::"
AI_OLD = arm_owner("GraphwarFunctionEvolutionator") + "::"
TURN = BOT_OLD + "handle_turn_info_event"
BACKTRACE = "std::sys::backtrace::__rust_begin_short_backtrace"
SPAWN = "std::thread::lifecycle::spawn_unchecked"
SHIM = "core::ops::function::FnOnce::call_once{{vtable.shim}}"
DROP = (
    "core::ptr::drop_in_place<" + SPAWN + "<" + TURN + "::{{closure}},()>::{{closure}}>"
)
CLOCK = "core::ops::function::impls::<impl core::ops::function::FnMut<A> for &mut F>::call_mut"
SLOW = "::<rand::rngs::thread::THREAD_RNG_KEY::__rust_std_internal_init_fn>"
SLOW_OLD = "std::sys::thread_local::native::lazy::Storage<T,D>::get_or_init_slow"
HASH = "::BuildHasher>::hash_one::<&u32>"


def links(m, turn, body):
    """The typed drop identifies the closure, and only one shim branch calls the worker."""
    launch = called(m, turn, SPAWN, 1)
    drop = m.one(DROP)
    tabs = []
    for i in function_insns(m, launch):
        if i.mnemonic != "lea":
            continue
        a = i.operands[1]
        if a.type == X86_OP_MEM and a.mem.base == X86_REG_RIP and not a.mem.index:
            v = i.address + i.size + a.mem.disp
            if m.relative_slots.get(v) == drop:
                tabs.append((i.address, v))
    check(len(tabs) == 1, ("spawn vtable", tabs))
    [(pc, vtable)] = tabs
    create = m.one("<std::sys::thread::unix::Thread>::new")
    check(pc < callsite(m, launch, create)[0], "late spawn table")
    check((m.rq(vtable + 8), m.rq(vtable + 16)) == (176, 8), "spawn layout")
    shim = m.relative_slots.get(vtable + 24)
    check(shim in m.sites(SHIM), "spawn shim")
    traces = set(m.sites(BACKTRACE))
    choices = [t for _, _, t in calls(m, shim) if t in traces]
    exact = [t for t in traces for _, _, dest in calls(m, t) if dest == body]
    check(
        len(set(choices)) == len(choices) == 2
        and len(exact) == 1
        and exact[0] in choices,
        ("bot worker wrapper", choices, exact),
    )
    return launch, exact[0]


class Launch(BotLaunch):
    def __init__(self, m, turn, body):
        self.direct, self.builder = True, False
        self.turn = turn
        self.end = min(pc for pc, _ in m.symbols if pc > turn)
        self.entry, self.thread = links(m, turn, body)


class Send(BotResultSend):
    def __init__(self, m, body):
        self.entry = called(m, body, "std::sync::mpmc::Sender<T>::send", 1)
        self.call, self.after = callsite(m, body, self.entry)
        self.direct = False
        self.vec_niche = 1 << 63  # Sender::send success on the verified 1.96 ABI.
        pcs = [
            callsite(m, body, m.one(AI_OLD + n))[0]
            for n in ("new", "calculate_functions", "calculate_functions_old")
        ]
        check(
            pcs[0] < min(pcs[1:]) and max(pcs) < self.call, "worker search/send order"
        )


def module_sites(m, turn):
    # Derive types from a real registry; the seven erased helpers are not
    # distinguishable by their names alone.
    m.names = m.symbols
    types = RoomSymbols.legacy_module_types(m, count=20)
    weak = set(m.sites(CONTAINER + "::get_module_wk"))
    used = [t for _, _, t in calls(m, turn) if t in weak]
    check(len(used) == len(set(used)) == 7, ("module sites", used))
    result = {}
    for entry in used:
        rc = m.invoke(entry, m.modules)
        check(
            m.rq(m.rq(m.modules) + 16) == 0 and rc in types and m.rq(rc) == 2,
            "registry Rc",
        )
        result[types[rc].removeprefix("Graphwar")] = entry
        m.wr(rc, pack("<Q", 1))
    check(
        result.keys()
        == {
            "ObstacleManager",
            "LifeManager",
            "TurnManager",
            "FunctionManager",
            "TeamManager",
            "ModeManager",
            "PlanePosManager",
        },
        ("bot managers", result),
    )
    return result


class LegacySymbols(Symbols):
    registry_prefix = "gw2_rebuild::bot_workers::Registry::"

    def __init__(self, syms, clock):
        self.path, self.sha, self.symbols = syms.path, syms.sha, syms.symbols
        m = RequestRoom(self.path, 78901, first=77)
        check(
            Counter(m.symbols) == Counter(self.symbols)
            and sha256(self.path.read_bytes()).hexdigest() == self.sha,
            "bot image changed",
        )
        turn = m.one(TURN)
        body = m.one(BOT_OLD + "computer_function_thread")
        self.launch = Launch(m, turn, body)
        self.send = Send(m, body)
        self.modules = module_sites(m, turn)
        self.join = called(
            m,
            m.one(BOT_OLD + "handle_tick"),
            "std::thread::lifecycle::JoinInner<T>::join",
            1,
        )
        searches = [
            m.one(AI_OLD + name)
            for name in ("calculate_functions", "calculate_functions_old")
        ]
        closing = self.registry_prefix + "is_closing"
        if any(n == closing for _, n in self.symbols):
            self.clock_site = None
            self.closing_site = m.one(closing)
            for owner in searches:
                for what in ("now", "elapsed"):
                    called(m, owner, "<std::time::Instant>::" + what, 1)
        else:
            self.closing_site = None
            timers = {called(m, owner, CLOCK, 2) for owner in searches}
            check(len(timers) == 1, "split clocks")
            self.clock_site = timers.pop()
        self.inline_stages = {}
        if not any(
            n.endswith("::ExtensionLibrary>::on_stage_deinit") for _, n in self.symbols
        ):
            for method in ("shutdown_func", "ffi_deinitialize_layer"):
                wrapper = called(
                    m,
                    m.one("godot_core::init::" + method),
                    "godot_core::private::handle_panic",
                    1,
                )
                called(m, wrapper, "gw2_rebuild::linux_signals::restore", 1)
                called(m, wrapper, self.registry_prefix + "shutdown", 1)
                self.inline_stages[method] = wrapper
            check(len(set(self.inline_stages.values())) == 2, "shared shutdown wrapper")
        self.callees = {
            SLOW: called(m, m.one("rand::rngs::thread::thread_rng"), SLOW_OLD, 1),
            HASH: called(m, turn, "core::hash::BuildHasher::hash_one", 3),
        }
        if self.clock_site is not None:
            self.callees[clock] = self.clock_site

    def launcher(self):
        return self.launch

    def sender(self, image):
        check(image.rd(self.send.call, 1) == b"\xe8", "expected direct send call")
        check(
            self.send.after
            + int.from_bytes(image.rd(self.send.call + 1, 4), "little", signed=True)
            == self.send.entry,
            "unexpected send target",
        )
        return self.send

    def manager_site(self, key):
        return self.modules[key]

    def worker_site(self, suffix):
        return self.pick(suffix)

    def pick(self, suffix):
        if suffix in self.callees:
            return self.callees[suffix]
        for prefix, old in ((AI, AI_OLD), (BOT, BOT_OLD)):
            if suffix.startswith(prefix):
                return self.one(old + suffix[len(prefix) :])
        return super().pick(suffix)

    def sites(self, name):
        if name == JOIN:
            return [self.join]
        if name in self.callees:
            return [self.callees[name]]
        return super().sites(name)


def resolve_bot(symbols, clock, packed):
    if not any(name == TURN for _, name in symbols.symbols):
        return symbols
    check(not packed and rustc_196(symbols.path), "unsupported legacy bot ABI")
    check(
        not any(
            name.startswith(("<" + BOT_OLD[:-2] + ">::", "<" + AI_OLD[:-2] + ">::"))
            for _, name in symbols.symbols
        ),
        "mixed bot symbols",
    )
    return LegacySymbols(symbols, clock)
