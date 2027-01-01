#!/usr/bin/env python3
"""Run room row creation, callback dispatch, hidden drain and owner drop in private Linux guests.

Keep real HashMap lookups, iterators, channel allocation, queued address copies and
destructors. Replace Godot, synthetic directory inputs and the join handoff.
"""

import argparse
import struct
from pathlib import Path
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from gdext_layout import linux_player_layout
from linux_oracle import LinuxOracle, REF_DIR
from player_machine import Machine, DI, SI, DX, CX, IP, SP, AX, rustc_196
from ready_copies import eq, pack, target
from room_list_oracle import Rooms, room, KEY, KEY6, GLOBAL, LAN, pack as addr
from room_lookup_oracle import Lookup, socket

REF = REF_DIR / "game/libgraphwarrust.so"
MAX = (1 << 64) - 1
OLD = ["sender", "receiver", "base", "rows"]
NEW = ["base", "rows", "sender", "receiver"]
WRITER = "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::new"
SOCK = "core::net::socket_addr::SocketAddr"


class Probe(Machine):
    buckets = LinuxOracle.buckets
    pair = Rooms.pair
    cast = Rooms.cast
    find = Rooms.find
    bind = Rooms.bind
    button = Rooms.button
    load = Rooms.load
    instantiate = Rooms.instantiate

    def wq(self, a, b):
        self.wr(a, pack(b))

    def hook(self, pc, f):
        if pc not in self.hooks:
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        self.hooks[pc] = f

    def trace(self, pc, f):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, *_: f(u), begin=pc, end=pc)

    def invoke(self, pc, *args, **kwargs):
        try:
            return super().invoke(pc, *args, **kwargs)
        except Exception as exc:
            exc.add_note(f"entry={pc:#x}, stop={self.uc.reg_read(IP):#x}, steps={self.steps[-5:]}")
            raise

    @classmethod
    def players(cls, path, previous=False):
        """Run each distinct GraphwarLanVBox drop entry in a fresh guest."""
        first = cls(path, previous, drop_index=0)
        yield first
        for index in range(1, len(first.drop_sites)):
            other = cls(path, previous, drop_index=index)
            eq(other.drop_sites, first.drop_sites)
            yield other

    def __init__(self, path=None, previous=False, *, drop_index=None):
        self.previous = previous
        self.orig = path is None
        super().__init__(path or REF, reference=self.orig)
        self.steps, self.events, self.order = [], [], []
        self.counter, self.buttons = 100, {}
        self.guard, self.init_rc, self.root = self.alloc(64), self.alloc(24), self.alloc(0x1800)
        self.loader, self.backend = self.alloc(0x400), self.alloc(0x400)
        self.wr(self.loader, pack(1, 1, 0))
        self.wr(self.backend, pack(1, 1, 0))
        self.wr(self.init_rc, pack(2, 1, 1))
        video = self.orig or any(n == WRITER for _, n in self.symbols)
        self.wq(self.root + (0x1668 if video else 0x168), self.backend)
        self.wq(self.root + (0x16A0 if video else 0x1A0), self.loader)
        self.old = self.orig or rustc_196(path)
        self.lan_absent = (1 << 63) + 1 if self.old else MAX - 1
        self.address = self.alloc(32)
        self.e = self
        if self.orig:
            eq(
                [self.rq(p) for p in (0x9BAC98, 0x9BB740, 0x9BBBC0, 0x9BBBC8, 0x9511E8)],
                [0x3C2530, 0x4F8E80, 0x457110, 0x458030, 0x3BA3E0],
            )
            init, self.process, self.drop = 0x4F8E80, 0x4F90B0, 0x3BA3E0
            eq(self.rq(0x9BB160), 0x8C04E0)
            self.send, self.direct = 0x3F4970, False
            self.hasher = 0x47EBE0
            seed = self.alloc(24)
            self.wr(seed, pack(123, 456, 1))
            self.hook(0x94ECD0, lambda _: seed)
            self.setup_original()
            Rooms.icons(self)
        else:
            init, self.process = (
                self.pick("::IVBoxContainer>::" + suffix) for suffix in ("init", "process")
            )
            # rustc 1.96 may emit two distinct copies of drop_in_place.
            self.drop_sites = sorted({
                pc
                for pc, n in self.symbols
                if n.startswith("core::ptr::drop_")
                and n.endswith("::<gw2_rebuild::graphwar_lan_vbox::GraphwarLanVBox>")
            })
            if not self.drop_sites:
                raise ValueError("missing GraphwarLanVBox drop entry")
            if drop_index is None:
                (self.drop,) = self.drop_sites
            else:
                self.drop = self.drop_sites[drop_index]
            self.send = None
            self.hasher = self.pick(f"::hash_one::<&{SOCK}>")
            self.hook(self.pick("::hashmap_random_keys"), lambda _: self.pair(123, 456))
            self.setup_player(path)
            Rooms.icons(
                self,
                [
                    self.pick("::hash_one::<&gw2_rebuild::graphwar_mode_manager::" + mode + "Mode>")
                    for mode in ("Axis", "Function", "Function", "Time")
                ],
            )

        base = self.alloc(24)
        self.wr(base, pack(self.init_rc, 12, 13))
        self.box = self.alloc(144) + 16
        self.wr(self.box - 16, b"\xcc" * 144)
        self.invoke(init, self.box, base)
        eq(self.rd(self.box - 16, 16), b"\xcc" * 16)
        eq(self.rd(self.box + 112, 16), b"\xcc" * 16)
        self.channel = self.rq(self.box + 8)
        eq(self.rd(self.box, 56), pack(1, self.channel, 1, self.channel, self.init_rc, 12, 13))
        eq(self.rd(self.box + 64, 24), bytes(24))
        eq(self.rd(self.box + 104, 1), b"\0")
        eq(self.rd(self.channel + 384, 16), pack(1, 1))
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.channel_write, begin=self.channel + 384, end=self.channel + 399
        )
        self.dropping = self.closed = False
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.base_write, begin=self.init_rc, end=self.init_rc + 7)
        self.observe_allocations()
        for name, (pc, suffix) in [
            ("lan", (0x457110, "::GraphwarLanBroadcasterV6>::get_game_info")),
            ("global", (0x458030, "::GraphwarServerBrokerHandler>::get_game_info")),
        ]:
            self.trace(pc if self.orig else self.pick(suffix), lambda u, n=name: self.lookup(u, n))
        self.watched = set()
        self.current = {}
        self.sent = []
        self.counts = []
        self.pending = []
        self.in_click = False
        self.init = init

    def observe_allocations(self):
        """Track Rust String capacity and lifetime independently of the displayed bytes."""
        self.history = []
        for name in ("alloc", "realloc", "dealloc"):
            pc = self.pick("__rustc::__rust_" + name)

            def track(u, fn=self.hooks[pc], op=name):
                p, n, a, cap = [u.reg_read(reg) for reg in (DI, SI, DX, CX)]
                if self.dropping and op == "dealloc" and p == self.table_ptr:
                    self.order.append("rows")
                if self.steps and self.steps[-1][-1] == "PlayerCount":
                    if op == "alloc":
                        self.history.append(("alloc", p, n))
                    elif op == "realloc":
                        self.history.append(("grow", n, cap))
                    else:
                        self.history.append(("free", self.rd(p, n)))
                if op == "dealloc" and p in self.counts:
                    eq(self.steps[-1][0], "text" if self.previous else "icon")
                    eq(sum(s[0] == "icon" for s in self.steps), 0 if self.previous else 4)
                    eq(self.rq(self.backend + 16), 1)
                    eq(self.rq(self.loader + 16), int(not self.previous))
                return fn(u)

            self.hooks[pc] = track

    def watch_callback(self, entry):
        """Locate the send used by the instantiated callback, even with an inlined Sender."""
        if entry in self.watched:
            return
        self.watched.add(entry)
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        candidates = (
            {0x3F4970: False}
            if self.orig
            else {
                pc: "::list::" in n
                for pc, n in self.symbols
                if n.endswith((f"::mpmc::Sender<{SOCK}>>::send", f"::list::Channel<{SOCK}>>::send"))
            }
        )
        matches = []
        for ins in cs.disasm_lite(self.rd(entry, 0x200), entry):
            if ins[2] == "ret":
                break
            callee = target(self, ins)
            if callee in candidates:
                matches.append((callee, ins[0] + ins[1]))
        ((send, after),) = matches
        if self.send is not None:
            eq(send, self.send)
        self.send, self.direct = send, candidates[send]
        if len(self.watched) == 1:
            self.trace(send, self.on_send)
        self.trace(after, self.after_send)

    def channel_write(self, u, access, address, size, value, extra):
        if self.dropping:
            eq((size, value), (8, self.rq(address) - 1))
            self.order.append({self.channel + 384: "sender", self.channel + 392: "receiver"}[address])

    def base_write(self, u, access, address, size, value, extra):
        if self.dropping:
            eq((size, value), (8, 1))
            self.order.append("base")

    def setup_original(self):
        for pc in (
            0x89B170,
            0x405DE0,
            0x405D20,
            0x406B00,
            0x406DF0,
            0x4066C0,
            0x4061A0,
            0x4071D0,
            0x407630,
            0x47FB90,
            0x88D750,
        ):
            self.hook(pc, lambda _: 0)
        self.hook(0x44AFA0, lambda _: self.pair(11, 12))
        self.hook(0x4DDEA0, lambda u: self.wr(u.reg_read(DI), pack(0, 0, 0, 11, 12, 13, 0)))
        for pc in (0x449AC0, 0x447E20):
            self.hook(pc, self.cast)
        for pc in (0x3AB590, 0x3AD570, 0x3AF0A0, 0x3AC770):
            self.hook(pc, self.find)
        self.hook(0x4095A0, lambda _: self.pair(self.guard, self.root))
        self.hook(0x4096B0, lambda u: self.bind(u, self.root))
        for pc in (0x8CA920, 0x8CAC40):
            self.hook(pc, lambda u: self.wq(u.reg_read(DI), 3))
        self.hook(0x3EC130, self.original_text)
        self.hook(0x5159A0, self.handoff)
        self.setup_common()

    def branch_hook(self, pc, suffix, func):
        options = {pc} if self.orig else {a for a, n in self.symbols if n.endswith(suffix)}
        if not options:
            raise ValueError(suffix)
        for site in options:
            self.hook(site, func)

    def setup_common(self):
        for pc, suffix, func in [
            (0x8AD040, "::CanvasItem>::is_visible_in_tree", lambda _: self.visible),
            (
                0x4DE050,
                "::save_load::load::<godot_core::gen::classes::packed_scene::re_export::PackedScene, &str>",
                self.load,
            ),
            (
                0x40CA50,
                "::PackedScene>::instantiate_as::<godot_core::gen::classes::control::re_export::Control>",
                self.instantiate,
            ),
            (0x8AEFF0, "::Node>::add_child_full", self.add),
            (0x4098F0, "::GraphwarButton>>::bind_mut", self.button),
            (
                0x89A820,
                "::BaseButton>::set_disabled",
                lambda u: self.steps.append(["disabled", u.reg_read(SI) & 255]),
            ),
            (
                0x8AEA80,
                "::Node>::queue_free",
                lambda u: self.steps.append(["free", self.rq(u.reg_read(DI))]),
            ),
            (
                0x41CE80,
                "::Texture2D> as core::clone::Clone>::clone",
                lambda u: self.pair(self.rq(u.reg_read(DI)), 1),
            ),
            (
                0x3EC6F0,
                "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>",
                lambda u: self.steps.append(["icon", self.rq(u.reg_read(SI))]),
            ),
        ]:
            self.branch_hook(pc, suffix, func)

    def bind_root(self):
        # rustc 1.96 can inline RawGd::bind_mut, merging the underlying
        # GdCellInner::borrow_mut with a different class's monomorphization.
        outer = {p for p, n in self.symbols if n.endswith("::GraphwarRootNode>>::bind_mut")}
        if outer:
            for p in outer:
                self.hook(p, lambda u: self.bind(u, self.root))
            return 23

        borrows = {
            p for p, n in self.symbols
            if "godot_cell::cell::GdCellInner<" in n and n.endswith(">>::borrow_mut")
        }
        # If only bind_mut was inlined, Storage::get_mut takes the cached
        # InstanceStorage pointer and loads the cell itself.
        storage = {
            p for p, n in self.symbols
            if n == (
                "<godot_core::storage::single_threaded::InstanceStorage<"
                "gw2_rebuild::graphwar_root_node::GraphwarRootNode> as "
                "godot_core::storage::instance_storage::Storage>::get_mut"
            )
        }
        end = {
            p for p, n in self.symbols
            if n.endswith("::GraphwarRootNode>::process_join_button_pressed")
            or n.endswith("::GraphwarBackend>::start_client_to_remote_server")
            or ("::GraphwarBackend>::start_client_to_remote_server::" in n and n.endswith("::network_client>"))
        }
        seen = []
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        for ins in cs.disasm_lite(self.rd(self.process, 0x800), self.process):
            callee = target(self, ins)
            if callee in end:
                break
            if callee in borrows or callee in storage:
                seen.append(callee)
        else:
            raise ValueError("join handoff not found")
        (site,) = seen
        cached = self.alloc(8)
        self.wq(cached, self.guard)

        def borrow(u):
            eq(u.reg_read(SI), cached if site in storage else self.guard)
            eq(self.rq(cached), self.guard)
            self.bind(u, self.root)

        self.hook(site, borrow)
        return cached

    def setup_player(self, path):
        layout = linux_player_layout(self, path)
        self.wr(layout.binding + layout.live, b"\1")
        ptr = self.alloc(8)
        self.wq(layout.binding + 0x11E0, ptr)
        self.hook(ptr, self.free_text)
        self.setup_common()
        cached = self.bind_root()
        for pc, n in self.symbols:
            if n.endswith(
                (">>::check_rtti", "::InitTracker>::assert_constructed", "::RefCounted>::unreference")
            ):
                self.hook(pc, lambda _: 0)
            if "::GraphwarNodes>::get_node_by_name_rec::<" in n and n.endswith(
                ("::Button>", "::Label>", "::GraphwarButton>")
            ):
                self.hook(pc, self.find)
        for suffix, f in [
            ("::GraphwarLanVBox>::root_node", lambda u: self.wr(u.reg_read(DI), pack(1, 21, 22, cached))),
            ("::GraphwarRootNode>>::bind", lambda _: self.pair(self.guard, self.root)),
            (
                "::BorrowState>::decrement_mut",
                lambda u: self.wq(u.reg_read(DI), 3 if self.old else MAX),
            ),
            (
                "::BorrowState>::decrement_shared",
                lambda u: self.wq(u.reg_read(DI), 3 if self.old else MAX),
            ),
            ("::Control>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>", self.cast),
            ("::Label>::set_text::<&alloc::string::String>", self.original_text),
        ]:
            self.branch_hook(None, suffix, f)
        for pc, n in self.symbols:
            if n.endswith(">>::from_obj_sys_weak"):
                self.hook(pc, lambda _: self.pair(11, 12))
            if n.endswith("::GString as core::str::traits::FromStr>::from_str"):
                self.hook(pc, self.make_text)
            if n.endswith("::Label>::set_text::<&godot_core::builtin::strings::gstring::GString>"):
                self.hook(pc, self.set_text)
            if n.endswith((
                "::GraphwarRootNode>::process_join_button_pressed",
                "::GraphwarBackend>::start_client_to_remote_server",
            )) or (
                "::GraphwarBackend>::start_client_to_remote_server::" in n
                and n.endswith("::network_client>")
            ):
                self.hook(pc, self.handoff)

    def add(self, u):
        arg = u.reg_read(SI)
        tag = self.rq(arg)
        eq(("child tag", tag), ("child tag", int(self.previous)))
        p = arg + 8 if tag == 0 else self.rq(arg + 8)
        eq(self.rd(p, 16), pack(self.counter, self.counter + 1))
        self.steps.append(["add", self.rq(p)])

    def capture(self, p, n):
        _, _, name = self.steps[-1]
        text = self.rd(p, n).decode()
        eq(self.rq(self.backend + 16), 1)
        if name == "RoomName":
            eq(p, self.name_ptr)
        else:
            eq(name, "PlayerCount")
            digits = text.strip().encode()
            eq(text, "  " + digits.decode() + "  ")
            eq(digits.isdigit(), True)
            history = [("alloc", 2, 1)]
            if self.previous:
                history.extend([("alloc", 8, 1)])
                cap = 8
                if n > cap:
                    history.append(("grow", 8, 16))
                    cap = 16
                history.append(("free", b"  "))
            else:
                cap = max(8, 2 + len(digits))
                history.extend([("alloc", len(digits), 1), ("grow", 2, cap)])
                if n > cap:
                    history.append(("grow", cap, 2 * cap))
                    cap *= 2
                history.append(("free", digits))
            eq(self.history, history)
            eq(self.blocks[p], (cap, 1))
            self.counts.append(p)
        self.steps.append(["text", text])

    def original_text(self, u):
        eq(self.previous, False)
        p = u.reg_read(SI)
        if self.steps[-1][-1] == "RoomName":
            eq(p, self.info_ptr)
        else:
            eq(self.STACK_BASE <= p < self.STACK_BASE + self.STACK_SIZE, True)
        self.capture(self.rq(p + 8), self.rq(p + 16))

    def make_text(self, u):
        eq(self.previous, True)
        self.capture(u.reg_read(DI), u.reg_read(SI))
        eq(self.token, None)
        self.token = self.alloc(8)
        return self.token

    def set_text(self, u):
        eq(self.rq(u.reg_read(SI)), self.token)

    def free_text(self, u):
        eq(self.rq(u.reg_read(DI)), self.token)
        self.token = None

    def lookup(self, u, name):
        eq(u.reg_read(DI), self.backend + (0x128 if name == "lan" else 0x240))
        eq(self.rq(self.backend + 16), 1)
        key = self.rd(u.reg_read(SI), 32)
        self.steps.append(["lookup", name, key.hex()])

    def source(self, local, broker):
        # Poison old records after replacing the directory between two callbacks.
        for old in self.current.values():
            if old:
                self.wr(old[0] - 32, b"\xa5" * 104)
        for name, row, offset, table, stride in (
            ("lan", local, 0x128, 0x1A0, 120),
            ("global", broker, 0x240, 0x248, 104),
        ):
            active = row is not None
            self.wq(
                self.backend + offset,
                (0 if active else self.lan_absent) if name == "lan" else (self.guard if active else 0),
            )
            self.current[name] = None
            if active:
                key = addr(row["key"] if row else KEY)
                dst = addr(row["address"] if row else LAN)
                p = Lookup.table(self, self.backend + table, key, stride, bool(row), dst)
                if row:
                    raw = row["title"].encode()
                    buf = self.alloc(len(raw))
                    self.wr(buf, raw)
                    self.wr(p, pack(len(raw), buf, len(raw)))
                    axis, func, turn, time = row["modes"]
                    self.wr(
                        p + 56,
                        struct.pack("<I6B", row["count"], func, turn, row["locked"], axis, time, 1),
                    )
                    self.current[name] = (p, buf)

    def handoff(self, u):
        ptr = u.reg_read(DI)
        if ptr == self.root:
            eq(self.rq(self.backend + 16), 0)
        else:
            eq((ptr, self.rq(self.backend + 16)), (self.backend + 24, MAX))
        val = self.rd(u.reg_read(SI), 32)
        eq(val, self.pending.pop(0))
        self.steps.append(["join", val.hex()])

    def on_send(self, u):
        eq(self.in_click, True)
        eq(self.rq(self.backend + 16), 0)
        if self.direct:
            eq(u.reg_read(SI), self.channel)
        else:
            eq(self.rd(u.reg_read(SI), 16), pack(1, self.channel))
        p = u.reg_read(DX)
        val = self.rd(p, 32)
        eq(self.STACK_BASE <= p < self.STACK_BASE + self.STACK_SIZE, True)
        self.sending = (u.reg_read(DI), val, self.rq(u.reg_read(SP)))

    def after_send(self, u):
        out, val, ret = self.sending
        eq((u.reg_read(IP), u.reg_read(AX)), (ret, out))
        if self.direct:
            eq(self.u32(out), 1 if self.closed else 2)
            out += 4
        if self.closed:
            eq(("returned address", self.rd(out, 32)), ("returned address", val))
        else:
            if not self.direct:
                eq(self.rd(out, 2), b"\x02\0")
            self.pending.append(val)
        self.sent.append(val)
        self.sending = None

    def click(self, handle, target, expected):
        self.steps = []
        env, vt = self.closure(handle)
        before = self.rd(env, 56)
        self.sent = []
        self.sending = None
        self.in_click = True
        self.watch_callback(self.rq(vt + 32))
        self.invoke(self.rq(vt + 32), env, 1, 0)
        eq(self.sending, None)
        self.in_click = False
        eq(self.rd(env, 56), before)
        eq(self.rq(self.backend + 16), 0)
        eq(("lookup order", [x[1] for x in self.steps]), ("lookup order", expected))
        eq(("sent", self.sent), ("sent", [] if target is None else [target]))
        self.events.append(
            (
                "click",
                handle,
                self.steps,
                ["closed" if self.closed else "sent", target.hex()] if target else [],
            )
        )

    def closure(self, handle):
        p = self.buttons[handle]
        eq(self.rq(p + 72), 1)
        vec = self.rq(p + 64)
        env, vt = self.rq(vec), self.rq(vec + 8)
        eq(self.blocks[env], (56, 8))
        eq(self.rd(env, 16), pack(1, self.channel))
        eq(self.rq(env + 48), self.backend)
        eq(self.rd(vt + 8, 16), pack(56, 8))
        return env, vt

    def frame(self, name, local, broker, global_=False, visible=True):
        self.source(local, broker)
        which = self.current["global" if global_ else "lan"]
        self.info_ptr, self.name_ptr = which if which else (None, None)
        self.steps, self.counts, self.token, self.history = [], [], None, []
        self.visible = visible
        self.wr(self.box + 104, bytes([global_]))
        self.invoke(self.process, self.box)
        eq(self.pending, [])
        eq(self.token, None)
        eq([p in self.frees for p in self.counts], [True] * len(self.counts))
        eq(self.rq(self.backend + 16), 0)
        eq(self.rq(self.loader + 16), 0)
        eq(self.rq(self.channel + 384), 1 + len(self.buttons))
        eq(self.rq(self.backend), 1 + len(self.buttons))
        rows = []
        for p in self.buckets(self.box + 56, 48):
            h = self.rq(p + 32)
            env, vt = self.closure(h)
            eq(self.rd(env + 16, 32), self.rd(p, 32))
            rows.append((h, self.rd(p, 32).hex()))
        eq(len(rows), self.rq(self.box + 80))
        self.events.append((name, self.steps, sorted(rows)))

    def close(self):
        ctrl, mask = self.rq(self.box + 56), self.rq(self.box + 64)
        self.table_ptr = ctrl - (mask + 1) * 48
        eq(self.table_ptr in self.blocks, True)
        self.dropping = True
        self.invoke(self.drop, self.box)
        self.dropping = False
        eq(self.rq(self.init_rc), 1)
        eq(self.table_ptr in self.frees, True)
        eq(self.rd(self.channel + 384, 16), pack(len(self.buttons), 0))
        self.closed = True

    def finish(self):
        # The guest drops each capture. The synthetic button owner releases the Box and Vec.
        for handle in sorted(self.buttons):
            env, vt = self.closure(handle)
            self.invoke(self.rq(vt), env)
            self.discard(env, 56, 8)
            p = self.buttons[handle] + 56
            self.discard(self.rq(p + 8), 16 * self.rq(p), 8)
        eq(self.rq(self.backend), 1)
        eq(self.channel in self.frees, True)
        eq(self.blocks, {})

    def run(self):
        local = room()
        world = room(KEY6, "全球 🌎", GLOBAL, 9, False, (0, 0, 1, 4))
        changed = room(KEY, "变化", "192.0.2.2:40001", 2**32 - 1, True, (1, 0, 1, 5))
        self.frame("hidden", local, world, visible=False)
        self.frame("local", local, world)
        self.frame("reuse", changed, world)
        self.frame("handler gone", None, world)
        self.source(local, world)
        self.click(110, addr(LAN), ["lan"])
        self.source(changed, world)
        self.click(110, addr(changed["address"]), ["lan"])
        self.frame("hidden drain", {}, world, visible=False)
        self.click(110, None, ["lan", "global"])
        self.frame("empty removes", {}, world)
        # Invoke a retained handler before the synthetic button owner is destroyed.
        self.source(None, room(KEY, "same key", GLOBAL))
        self.click(110, addr(GLOBAL), ["global"])
        self.frame("global", local, world, True)
        self.click(120, addr(GLOBAL), ["lan", "global"])
        self.frame("both", room(KEY6, "override", LAN), world, True)
        self.click(120, addr(LAN), ["lan"])
        self.frame("global gone", None, None, True)
        self.frame("global empty", None, {}, True)
        self.frame("recreate", local, world)
        self.frame("zero", room(count=0), world)
        self.frame("five digits", room(count=12345), world)
        target = socket("fe80::1", 40101, 31, 7)
        self.wr(self.current["lan"][0] + 24, target)
        self.click(130, target, ["lan"])
        self.frame("flush scoped", local, world, visible=False)
        self.close()
        self.click(130, addr(LAN), ["lan"])
        self.source(None, world)
        self.click(120, addr(GLOBAL), ["global"])
        self.finish()
        eq(self.order, OLD if self.previous else NEW)
        eq(len(self.events), 23)
        eq(sum(row[0] == "click" for row in self.events), 9)
        print(f"init={self.init:#x} process={self.process:#x} send={self.send:#x} drop={self.drop:#x}")
        print(
            "drop",
            " -> ".join(self.order),
            "child tag",
            int(self.previous),
            "label",
            "&GString" if self.previous else "&String",
        )
        return self.events


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--check", action="store_true", required=True)
    args.add_argument("--player", type=Path, action="append", default=[])
    args.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="Require borrowed child argument, &GString and channel-first destruction.",
    )
    args.add_argument(
        "--negative", action="store_true", help="Mutate four reference sites in fresh guests."
    )
    opts = args.parse_args()
    if not __debug__:
        raise SystemExit("Use Python without -O for imported oracle assertions.")
    reference = Probe()
    expected = reference.run()
    print("reference", len(expected), "frames and callbacks")
    for paths, previous in ((opts.player, False), (opts.previous, True)):
        for path in paths:
            for probe in Probe.players(path, previous):
                actual = probe.run()
                for x, y in zip(actual, expected, strict=True):
                    eq(x, y)
                print(
                    "previous" if previous else "candidate",
                    len(expected),
                    "common frames and callbacks matched",
                )
    if opts.negative:
        negative()


def negative():
    for pc, before, after, tag in (
        (0x4F021B, "751a", "9090", "lookup order"),
        (0x4F0254, "7430", "eb30", "sent"),
        (0x3F5453, "410f10442402", "410f10442403", "returned address"),
        (0x4F98B6, "48c744241000000000", "48c744241001000000", "child tag"),
    ):
        guest = Probe()
        old, new = bytes.fromhex(before), bytes.fromhex(after)
        eq(guest.rd(pc, len(old)), old)
        eq(len(old), len(new))
        guest.wr(pc, new)
        try:
            guest.run()
        except ValueError as exc:
            observed, wanted = exc.args[0]
            eq((observed[0], wanted[0]), (tag, tag))
            print(f"negative {pc:#x}: {tag} mismatch detected")
        else:
            raise ValueError(f"undetected guest edit at {pc:#x}")


if __name__ == "__main__":
    main()
