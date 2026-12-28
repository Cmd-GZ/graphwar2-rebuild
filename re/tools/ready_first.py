"""Run the Linux ready prefix between the first base guard and play screen.

The original and player execute the ordinary button manager constructor,
the Node -> Node cast, field writes, branches and releases. Substitute Godot
objects, input binding, recursive lookups, the keypad and an empty child
array. Check failed lookups against the source used for each build.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import re
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15, UC_X86_REG_EFLAGS

from gdext_layout import player_layout
from linux_oracle import REF_DIR, REPO_ROOT
from node_query_pair import window_unwrap
from ready_copies import base_return_slot, cast_location, ready_root_spill, receiver_call, seed_receiver
from player_machine import Machine, DI, SI, DX, CX, R8, IP, SP

PREVIOUS = "cfd0eab24ea6e2ecfa1cea4021c5bc816c23761409b51579a2228ecd47129fbb"
ROOT, TREE, WINDOW, INPUT, PLANE, PLAY, SCREEN = 31, 47, 53, 67, 71, 79, 83
NAMES = ("GraphwarFunctionInput", "GraphwarPlane", "PlayScreen", "ScreensControl")
LOCATIONS = (
    ((1313, 98), (1329, 90), (1342, 109), (1352, 128)),
    ((2458, 14), (2474, 18), (2486, 89), (2497, 91)),
)


def eq(actual, expected):
    if actual != expected:
        raise AssertionError((actual, expected))


def words(*v):
    return struct.pack(f"<{len(v)}Q", *v)


def gd(v):
    return v, v + 1000


def user(v):
    return (*gd(v), v + 2000)


class End(Exception):
    pass


def folded_name(m, target, index):
    """Execute constant-length comparisons. Some builds still pass an expected string."""
    name = NAMES[index].encode()
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    ops = list(cs.disasm_lite(m.rd(target, 0x250), target))
    candidates = [
        (j, int(match[1], 0))
        for j, (_, _, op, arg) in enumerate(ops)
        if op == "cmp"
        and (match := re.fullmatch(r"qword ptr \[rsp \+ (0x[\da-f]+)\], (0x[\da-f]+)", arg))
        and int(match[2], 0) == len(name)
    ]
    if not candidates:
        return "pair"
    ((j, disp),) = candidates
    pc = ops[j][0]
    if m.ref:
        eq(pc, (0x3ADA3E, 0x3AE11E, 0x3ABE5B)[index])
    eq(ops[j + 1][2], "jne")
    end = int(ops[j + 1][3], 0)
    (k,) = [i for i, op in enumerate(ops) if op[0] == end]
    eq(ops[k - 1][2], "je")
    eq(3 < k - j < 16, True)
    eq(any(op == "call" or op.startswith("j") for _, _, op, _ in ops[j + 2 : k - 1]), False)
    pointer = any("ptr [r14" in arg for _, _, _, arg in ops[j:k])
    if pointer:
        eq(index, 2)
        eq(("mov", "r14, rcx") in [op[2:] for op in ops[:12]], True)
    sp = m.STACK_BASE + m.STACK_SIZE - 0x2000
    m.uc.reg_write(SP, sp)
    m.wr(sp + disp, words(len(name)))
    m.wr(sp + 0x100, name)
    m.uc.reg_write(UC_X86_REG_R14, sp + 0x100)
    m.uc.reg_write(DI, sp + 0x200)
    for n in range(-1, len(name)):
        probe = bytearray(name)
        if n >= 0:
            probe[n] ^= 1
        m.wr(sp + 0x200, bytes(probe))
        m.uc.emu_start(pc, ops[k - 1][0], count=16)
        eq(m.uc.reg_read(IP), ops[k - 1][0])
        eq(bool(m.uc.reg_read(UC_X86_REG_EFLAGS) & 0x40), n < 0)
    print("verified length", hex(pc), len(name), NAMES[index], "pointer" if pointer else "constants")
    return "ptr" if pointer else "constant"


def source_locations(path):
    """Derive the four actual unwrap positions from the matching player's sources."""
    lines = path.read_text().splitlines()
    (start,) = [i for i, s in enumerate(lines) if s.strip() == "fn ready(&mut self) {"]
    result = []
    for ty in ("GraphwarFunctionInput", "GraphwarPlane", "Node", "Control"):
        method = "get_node_by_name" if len(result) < 2 else "get_node_by_name_rec"
        i = next(j for j in range(start, len(lines)) if f"GraphwarNodes::{method}::<{ty}>(" in lines[j])
        j = next(k for k in range(i, i + 8) if ".unwrap()" in lines[k])
        result.append((j + 1, lines[j].index("unwrap()") + 1))
        start = j + 1
    return tuple(result), window_unwrap(path.with_name("graphwar_nodes.rs"))


def player_sites(m, path):
    """Trace the root to the first BaseMut call through a register or a spill."""
    layout = player_layout(path, arch="x86_64")
    eq(m.rq(layout.got), layout.binding)
    eq(m.pick("::BindingStorage>::storage::BINDING"), layout.binding)
    m.live, m.flag = layout.binding, layout.live
    ready = m.pick("::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready")
    end = min(pc for pc, _ in m.symbols if pc > ready)
    code = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(ready, end - ready), ready))

    def target(ins):
        pc, size, op, arg = ins
        if op != "call":
            return None
        if arg.startswith("0x"):
            return int(arg, 0)
        if hit := re.fullmatch(r"qword ptr \[rip ([+-]) (0x[0-9a-f]+)\]", arg):
            return m.rq(pc + size + int(hit[1] + hit[2], 0))

    base = m.pick("::GraphwarRootNode as godot_core::obj::traits::WithBaseField>::base_mut")
    play = m.pick("::GraphwarPlayScreenControl>::new")
    start = next(i for i, c in enumerate(code) if target(c) == base)
    (finish,) = [i for i, c in enumerate(code) if target(c) == play]
    eq(start < finish, True)
    prefix = code[start:finish]
    self_reg = code[9][3].split(", ")[0]
    eq(code[9][2:], ("mov", self_reg + ", rdi"))
    m.stack_root = None
    if code[start - 1][2:] == ("mov", "rsi, " + self_reg):
        m.root_register = {"r12": UC_X86_REG_R12, "r13": UC_X86_REG_R13, "r15": UC_X86_REG_R15}[self_reg]
        for _, _, op, args in code[10 : start - 1]:
            if re.fullmatch(self_reg + "[bdw]?", args.split(", ")[0]):
                eq(op in {"test", "cmp", "push"}, True)
        first = start - 2
    elif code[start - 1][2:] in (("mov", "rsi, r12"), ("mov", "rsi, r15")):
        via = code[start - 1][3].split(", ")[1]
        m.stack_root = ready_root_spill(m, ready, code[start - 2][0], via)
        first = start - 3
    else:
        m.stack_root = ready_root_spill(m, ready, code[start - 1][0], "rsi")
        first = start - 2
    m.guard_slot = base_return_slot(code, first, False)
    if m.stack_root is not None:
        eq(m.stack_root + 8 <= m.guard_slot or m.guard_slot + 40 <= m.stack_root, True)
    m.start = code[first][0]
    (m.backend_off,) = {
        int(v[1], 0)
        for _, _, op, arg in prefix[-12:]
        if op == "mov" and (v := re.fullmatch(r"rdx, qword ptr \[r\d+ \+ (0x1(?:6)?68)\]", arg))
    }
    # Derive the receiver's None tag independently of the guard's Result.
    m.rx_site, m.inline_rx, m.empty_rx = receiver_call(m, prefix, 0x90, m.stack_root)
    m.casts = [ins[0] for ins in prefix if target(ins) == m.root_cast]
    eq(len(m.casts), 0 if m.old else 4)
    for pc in m.casts:
        eq(m.rd(pc, 1), b"\xe8")
    return base, m.base_guard_drop(ready), play


class Early(Machine):
    def __init__(self, player=None, *, previous=False, source=None):
        self.ref = player is None
        self.old = previous
        self.gd_file, self.gd_line = cast_location(player)
        if previous:
            eq(sha256(player.read_bytes()).hexdigest(), PREVIOUS)
        super().__init__(player or REF_DIR / "game/libgraphwarrust.so", reference=self.ref)
        node = "::owned_cast::<godot_core::gen::classes::node::re_export::Node>"
        if self.ref:
            self.start, self.backend_off, self.empty_rx = 0x3A2F78, 0x1668, 3
            self.rx_site, self.inline_rx = 0x3A3669, False
            self.guard_slot = 0x100
            self.live, self.flag, self.stack_root = 0x9C18F0, 0x14F0, 0x58
            self.casts = [0x3A30EF, 0x3A3489, 0x3A396F, 0x3A3AE4]
            self.root_cast = 0x447D10
            self.locations, self.window = LOCATIONS[0], (8, 62)
            base, leave, play = 0x3A0810, 0x47FB90, 0x3DC7F0
        else:
            self.root_cast = self.pick(
                "::gd::Gd<godot_core::gen::classes::node::re_export::Node>>" + node
            )
            base, leave, play = player_sites(self, player)
            self.locations, self.window = (
                (LOCATIONS[1], (22, 47)) if self.old else source_locations(source)
            )
        self.uc.hook_add(UC_HOOK_CODE, self.before_cast, begin=self.root_cast, end=self.root_cast)
        self.uc.hook_add(UC_HOOK_CODE, self.before_drop, begin=self.rx_site, end=self.rx_site)
        self.hook(base, self.base_mut)
        self.hook(leave, self.leave)
        self.hook(play, self.final)
        for pc, suffix, fn in (
            (0x8B0890, "::Node>::get_tree", self.get_tree),
            (0x8AA9B0, "::SceneTree>::get_root", self.get_root),
            (0x8B3960, "::Window>::set_layout_direction", self.direction),
            (
                0x448170,
                "::gd::Gd<godot_core::gen::classes::window::re_export::Window>>" + node,
                self.window_cast,
            ),
            (0x8AA900, "::Node as godot_core::obj::traits::GodotClass>::class_id", lambda _: 101),
            (0x409070, "::Node>>::is_dynamic_class", self.cast),
            (0x409B30, "::GraphwarFunctionInput>>::bind_mut", self.bind),
            (0x3AACA0, "::ButtonManager>::find_buttons", self.buttons),
            (0x3F0270, "::FunctionButtonManager>::new", self.keypad),
            (0x8AF300, "::Node>::get_children_full", self.children),
            (0x8BC750, "::AnyArray>::len", lambda _: 0),
            (0x8CF3E0, "::BindingStorage>::ensure_main_thread", lambda _: None),
            (0x925410, "core::option::unwrap_failed", self.missing),
            (0x925430, "core::result::unwrap_failed", self.upcast_error),
        ):
            self.hook(pc if self.ref else self.pick(suffix), fn)
        # Let the image return the guard Result in its native layout.
        release = 0x8CA920 if self.ref else self.pick("::BorrowState>::decrement_mut")
        self.uc.hook_add(UC_HOOK_CODE, self.decrement, begin=release, end=release)
        self.rtti_sites = {}
        for ty, pc, name in (
            (ROOT, 0x4068F0, "Node"),
            (TREE, 0x405A60, "SceneTree"),
            (WINDOW, 0x405EB0, "Window"),
            (INPUT, 0x407400, "GraphwarFunctionInput"),
            (SCREEN, 0x4066C0, "Control"),
        ):
            hits = (
                {pc}
                if self.ref
                else {p for p, s in self.symbols if s.endswith(f"::{name}>>::check_rtti")}
            )
            eq(bool(hits), True)
            self.rtti_sites[ty] = hits
            for addr in hits:
                self.hook(addr, self.rtti(ty))
        self.arguments = []
        for i, (pc, name) in enumerate(
            ((0x3AD900, NAMES[0]), (0x3ADFE0, NAMES[1]), (0x3ABD20, "Node"), (0x3ACB00, "Control"))
        ):
            if not self.ref:
                (pc,) = {
                    p
                    for p, s in self.symbols
                    if "::GraphwarNodes>::get_node_by_name_rec::<" in s and s.endswith(f"::{name}>")
                }
            self.arguments.append(folded_name(self, pc, i) if i != 3 else "pair")
            self.hook(pc, self.query(i))
        self.wr(self.live + self.flag, b"\1")
        free_array = self.alloc(16)
        self.wr(self.live + 0xC10, words(free_array))
        self.hook(free_array, self.free_array)
        self.heap = self.heap_ptr

    def hook(self, pc, fn):
        eq(pc in self.hooks, False)
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def pair(self, u):
        return u.reg_read(SI), u.reg_read(DX)

    def event(self, *values):
        self.log.append(values)
        self.at.append(self.rq(self.uc.reg_read(SP)))

    def before_cast(self, u, *_):
        eq(self.pair(u), gd(ROOT))
        self.calls.append(self.rq(u.reg_read(SP)) - 5)

    def cast(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(*gd(ROOT)))
        eq(u.reg_read(SI), 101)
        self.event("root cast", len(self.calls))
        return int(self.fail != f"cast{len(self.calls)}")

    def base_mut(self, u):
        eq(u.reg_read(SI), self.root)
        eq(self.guard, None)
        self.guard = u.reg_read(DI)
        eq(self.guard, self.sp + self.guard_slot)
        self.wr(self.guard + 24, words(*gd(ROOT)))
        self.event("base")
        return self.guard

    def leave(self, u):
        eq(self.guard, u.reg_read(DI))
        self.event("leave")
        self.guard = None

    def get_tree(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(*gd(ROOT)))
        self.event("tree")
        u.reg_write(DX, gd(TREE)[1])
        return TREE

    def get_root(self, u):
        eq(self.rd(u.reg_read(SI), 16), words(*gd(TREE)))
        self.windows += 1
        self.event("window", self.windows)
        self.wr(
            u.reg_read(DI),
            words(int(self.fail != f"window{self.windows}"), *gd(WINDOW)),
        )
        return u.reg_read(DI)

    def direction(self, u):
        eq(self.guard is not None, True)
        eq(self.rd(u.reg_read(DI), 16), words(*gd(WINDOW)))
        eq(u.reg_read(SI), 2)
        self.event("direction", 2)

    def window_cast(self, u):
        eq(self.pair(u), gd(WINDOW))
        self.event("window cast", self.windows)
        self.wr(u.reg_read(DI), words(int(self.fail == f"wcast{self.windows}"), *gd(WINDOW)))
        return u.reg_read(DI)

    def rtti(self, ty):
        def called(u):
            eq(self.rd(u.reg_read(DI), 16), words(*gd(ty)))
            name = self.rd(*self.pair(u)).decode()
            if name not in ("clone", "upcast_ref", "cast"):
                raise AssertionError(name)
            self.event("rtti", ty, name)

        return called

    def query(self, i):
        def called(u):
            eq(self.guard, None)
            eq(self.pair(u), gd(WINDOW if i < 2 else ROOT))
            if self.arguments[i] == "ptr":
                eq(self.rd(u.reg_read(CX), len(NAMES[i])), NAMES[i].encode())
            elif self.arguments[i] == "pair":
                eq(u.reg_read(R8), len(NAMES[i]))
                eq(self.rd(u.reg_read(CX), u.reg_read(R8)), NAMES[i].encode())
            self.event("query", NAMES[i])
            tag = int(self.fail != f"missing{i + 1}")
            payload = (user(INPUT), user(PLANE), gd(PLAY), gd(SCREEN))[i]
            self.wr(u.reg_read(DI), words(tag, *payload))
            return u.reg_read(DI)

        return called

    def bind(self, u):
        src = u.reg_read(SI)
        eq(self.rd(src, 24), words(*user(INPUT)))
        eq(self.rd(self.root, 32), words(1, *user(INPUT)))
        kind = "field" if src == self.root + 8 else "stack"
        if kind == "stack":
            eq(self.sp <= src <= self.sp + 0x400, True)
        if self.borrowed_from:
            eq(src, self.borrowed_from)
        self.borrowed_from = src
        eq(self.bind_live, False)
        self.bind_live = True
        self.event("bind", kind)
        eq(self.rq(self.guard_cell + 24), 0)
        self.wr(self.guard_cell + 24, words(1))
        self.wr(u.reg_read(DI), words(self.guard_cell, self.input, 1))
        return u.reg_read(DI)

    def decrement(self, u, *_):
        eq(u.reg_read(SI), self.guard_cell + 16)
        eq(self.bind_live, True)
        slot = self.input + 0x58 + 16 * self.installed
        eq(self.rq(self.rq(slot)), self.backend)
        self.event("release", self.installed)
        self.installed += 1
        self.bind_live = False
        eq(self.rq(self.guard_cell + 24), 1)

    def before_drop(self, u, *_):
        eq(u.reg_read(DI), self.root + 0x90 + 8 * self.inline_rx)
        eq(self.rd(self.root + 0x90, 16), words(1, self.old_channel))
        eq(self.rq(self.old_channel + 0x188), 2)
        self.rx_drops += 1

    def buttons(self, u):
        eq(self.rq(self.guard_cell + 24), 0)
        eq(self.pair(u), gd(ROOT))
        eq(self.rq(self.root + 0x90), 1)
        channel = self.rq(self.root + 0x98)
        eq(self.blocks.get(channel), (0x200, 0x80))
        eq(self.rd(channel + 0x180, 16), words(1, 1))
        eq(self.rx_drops, int(self.had_rx))
        eq(self.rq(self.old_channel + 0x188), 2 - self.rx_drops)
        eq(self.rd(self.root + 32, 32), words(1, *user(PLANE)))
        eq(self.installed, 2)
        self.event("buttons")
        self.ordinary = u.reg_read(DI) - 24

    def keypad(self, u):
        eq((u.reg_read(DI), u.reg_read(SI)), gd(PLAY))
        eq(self.rd(u.reg_read(DX), 24), words(*user(INPUT)))
        eq(self.rq(self.root + self.backend_off + 80), self.ordinary)
        eq(self.rq(u.reg_read(CX)), self.backend)
        self.event("keypad")
        return self.keypad_rc

    def children(self, u):
        eq(self.rq(self.root + self.backend_off + 88), self.keypad_rc)
        eq(self.pair(u)[1], 0)
        eq(self.rd(u.reg_read(SI), 16), words(*gd(SCREEN)))
        self.wr(u.reg_read(DI) + 16, words(127))
        self.event("children")
        return u.reg_read(DI)

    def free_array(self, u):
        eq(self.rq(u.reg_read(DI)), 127)
        self.event("array drop")

    def loc(self, a):
        return (
            self.rd(self.rq(a), self.rq(a + 8)).decode().split("/")[-1],
            self.u32(a + 16),
            self.u32(a + 20),
        )

    def missing(self, u):
        raise End("missing", *self.loc(u.reg_read(DI)))

    def upcast_error(self, u):
        p = u.reg_read(R8)
        path = self.rd(self.rq(p), self.rq(p + 8))
        eq(path.endswith(self.gd_file.encode()), True)
        eq(self.rd(u.reg_read(DI), u.reg_read(SI)).startswith(b"Upcast failed."), True)
        raise End("upcast", *self.loc(u.reg_read(R8)))

    def final(self, u):
        eq((u.reg_read(DI), u.reg_read(SI)), gd(ROOT))
        eq((u.reg_read(DX), u.reg_read(CX)), (self.backend, self.loader))
        eq((self.rq(self.backend), self.rq(self.loader)), (5, 2))
        raise End("play")

    def run(self, fail=None, *, had_rx=False):
        self.log, self.calls, self.at = [], [], []
        self.guard = self.borrowed_from = None
        self.bind_live = False
        self.installed = self.windows = 0
        self.fail = fail
        self.heap_ptr = self.heap
        self.blocks.clear()
        self.wr(self.heap, bytes(0x8000))
        self.root = self.alloc(0x2000)
        self.guard_cell, self.input = self.alloc(48), self.alloc(256)
        self.backend, self.loader, self.keypad_rc = [self.alloc(32) for _ in range(3)]
        for off, ptr in ((0, self.backend), (56, self.loader)):
            self.wr(ptr, words(1, 1, 0))
            self.wr(self.root + self.backend_off + off, words(ptr))
        self.rx_drops, self.had_rx = 0, had_rx
        self.old_channel = seed_receiver(self, self.root + 0x90, self.empty_rx, had_rx)
        self.sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.wr(self.sp - 0x2000, bytes(0x3000))
        self.uc.reg_write(SP, self.sp)
        if self.stack_root is not None:
            self.wr(self.sp + self.stack_root, words(self.root))
        if self.ref or self.stack_root is None:
            self.uc.reg_write(UC_X86_REG_R13 if self.ref else self.root_register, self.root)
        try:
            self.uc.emu_start(self.start, self.RET_SENTINEL, count=8192)
        except End as stop:
            return stop.args
        except Exception:
            print("failed", hex(self.uc.reg_read(IP)), self.log[-4:])
            raise
        raise AssertionError(("unexpected termination", hex(self.uc.reg_read(IP))))


def verify_names(m):
    """The first three specializations fold the literal into the recursive body."""
    for pc, off, n in (
        (0x3ADA3E, 0x28, 21),
        (0x3AE11E, 0x28, 13),
        (0x3ABE5B, 0x20, 10),
    ):
        eq(m.rd(pc, 6), b"\x48\x83\x7c\x24" + bytes((off, n)))

    def literal(pc):
        eq(m.rd(pc, 3), b"\x66\x0f\x74")
        (disp,) = struct.unpack("<i", m.rd(pc + 4, 4))
        return m.rd(pc + 8 + disp, 16)

    for i, first, second in (
        (0, literal(0x3ADA4A), literal(0x3ADA57)),
        (1, m.rd(0x3AE129 + 2, 8), m.rd(0x3AE13A + 2, 8)),
        (2, m.rd(0x3ABE66 + 2, 8), m.rd(0x3ABE77 + 3, 4)[:2]),
    ):
        target = NAMES[i].encode()
        eq(first, target[: len(first)])
        eq(second, target[-len(second) :])


def checks(m):
    """Check the successful trace and each reachable simulated miss."""
    if m.ref:
        verify_names(m)
    eq(m.run(), ("play",))
    baseline = list(m.log)
    m.clone_sites = {
        i: pc - 5 for i, (pc, e) in enumerate(zip(m.at, baseline, strict=True)) if e[-1] == "clone"
    }
    eq(m.calls, m.casts)
    eq(baseline.count(("rtti", ROOT, "clone")), 7)
    eq(baseline.count(("rtti", INPUT, "clone")), 1 if m.old else 2)
    eq(baseline.count(("bind", "field" if m.old else "stack")), 2)
    eq(
        [
            e[0]
            for e in baseline
            if e[0]
            in (
                "query",
                "bind",
                "release",
                "buttons",
                "keypad",
                "children",
                "array drop",
            )
        ],
        [
            "query",
            "bind",
            "release",
            "bind",
            "release",
            "query",
            "buttons",
            "query",
            "keypad",
            "query",
            "children",
            "array drop",
        ],
    )
    eq([e[1] for e in baseline if e[0] == "query"], list(NAMES))
    print("ready", len(baseline), "root casts", list(map(hex, m.calls)))
    print(
        "clone and bind returns",
        [(hex(pc), e) for e, pc in zip(m.log, m.at, strict=True) if e[0] == "bind" or e[-1] == "clone"],
    )

    def prefix(case, event, result):
        j = baseline.index(event)
        eq(m.run(case), result)
        eq(m.log, baseline[: j + 1])
        print(case, "=>", result, "events", j + 1)

    eq(m.run(had_rx=True), ("play",))
    eq(m.log, baseline)
    eq(m.rx_drops, 1)
    eq(m.run("window1"), ("play",))
    eq(
        m.log,
        [e for e in baseline if e not in (("rtti", WINDOW, "upcast_ref"), ("direction", 2))],
    )
    print("window1 => skipped direction only")
    upcast = ("upcast", "gd.rs", m.gd_line, 14)
    for i in (2, 3):
        prefix(
            f"window{i}",
            ("window", i),
            ("missing", "graphwar_nodes.rs", *m.window),
        )
        prefix(f"wcast{i}", ("window cast", i), upcast)
    for i, pos in enumerate(m.locations, start=1):
        prefix(
            f"missing{i}",
            ("query", NAMES[i - 1]),
            ("missing", "graphwar_root_node.rs", *pos),
        )
        if not m.old:
            prefix(f"cast{i}", ("root cast", i), upcast)

    # Verify that the class-ID hook controls the real cast, even in the older
    # image whose ready routine never reaches this conversion.
    addr = m.alloc(24)
    for failed in (0, 1):
        m.calls = []
        m.fail = "cast1" if failed else None
        eq(m.invoke(m.root_cast, addr, *gd(ROOT)), addr)
        eq(m.rd(addr, 24), words(failed, *gd(ROOT)))
        eq(m.log[-2:], [("rtti", ROOT, "cast"), ("root cast", 1)])
    print("isolated Node -> Node success and failure both observed")
    return baseline


def check_difference(a, b):
    """Demand all 11 differences in their exact order and no other drift."""
    expected = list(a)
    for i in range(1, 5):
        j = expected.index(("root cast", i))
        eq(expected[j - 2 : j], [("rtti", ROOT, "clone"), ("rtti", ROOT, "cast")])
        del expected[j - 1 : j + 1]
    j = expected.index(("query", NAMES[0])) + 1
    eq(
        expected[j : j + 5],
        [
            ("rtti", INPUT, "clone"),
            ("bind", "stack"),
            ("release", 0),
            ("bind", "stack"),
            ("release", 1),
        ],
    )
    expected[j : j + 5] = [
        ("bind", "field"),
        ("release", 0),
        ("bind", "field"),
        ("release", 1),
    ]
    eq(b, expected)


def negatives(image, baseline, path=None, source=None):
    """Remove a clone in private memory. The altered path must still reach play."""
    for index, obj in (
        (baseline.index(("rtti", INPUT, "clone")), INPUT),
        (baseline.index(("root cast", 3)) - 2, ROOT),
    ):
        eq(baseline[index], ("rtti", obj, "clone"))
        pc = image.clone_sites[index]
        m = Early(path, source=source)
        eq(m.rd(pc, 1), b"\xe8")
        dest = pc + 5 + int.from_bytes(m.rd(pc + 1, 4), "little", signed=True)
        eq(dest in image.rtti_sites[obj], True)
        m.wr(pc, b"\x90" * 5)
        eq(m.run(), ("play",))
        eq(m.log, baseline[:index] + baseline[index + 1 :])
        try:
            eq(m.log, baseline)
        except AssertionError:
            print("rejected skipped clone", hex(pc), "event", index)
        else:
            raise AssertionError("missing clone accepted")


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, help="7d5eee14 with 477501f and lazy tables")
    ap.add_argument("--player", action="append", type=Path, default=[])
    ap.add_argument("--source", type=Path, default=REPO_ROOT / "src/graphwar_root_node.rs")
    ap.add_argument("--negative", action="store_true", help="skip two clones in each matching image")
    args = ap.parse_args()
    ref = Early()
    original = checks(ref)
    if args.negative:
        negatives(ref, original)
    if args.previous:
        check_difference(original, checks(Early(args.previous, previous=True)))
        print("confirmed historical differences")
    for path in args.player:
        m = Early(path, source=args.source)
        eq(checks(m), original)
        print("matched", path.name)
        if args.negative:
            negatives(m, original, path, args.source)


if __name__ == "__main__":
    main()
