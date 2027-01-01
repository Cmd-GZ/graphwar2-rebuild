#!/usr/bin/env python3
"""Check five Windows string handoffs and cleanup paths using the actual PE tables.

Validate the personality address and select an LSDA landing pad. Enter it
with a synthetic exception and observe calls up to _Unwind_Resume. The OS
unwinder, personality, slow releases and allocator do not run. For 2.0.50
the last-reference case is modeled at the outer Rc drop entry.
"""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack, unpack

from desktop_history import RUST, release_path, releases
from itch_reference import require
from parser_boundaries import pe_machine
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import x86_const as x
from v3_gap_b6_backend_drop import parse_lsda
from win_names import PE

BASE = 0x41000000
EVENT = BASE + 0x100
WEAK = BASE + 0x200
STREAM = BASE + 0x280
REQ_QUEUE = BASE + 0x300
TARGET_RC = BASE + 0x1000
PLAYER_RC = BASE + 0x2000
QUEUE_RC = BASE + 0x3000
CTRL_BUF = BASE + 0x5000
QUEUE_BUF = BASE + 0x6000
A_PTR = BASE + 0x8000
B_PTR = BASE + 0x9000
STACK_TOP = BASE + 0x1F000 - 8  # Win64 function entry, after the return address
RET_SENTINEL = BASE + 0x1FFF0
SYNTHETIC_EXC = 0x61BACED

HIGH = 1 << 63
MASK = 2 * HIGH - 1
KEY = 0x2468ACE
CID = 0x13579BDF

A_HDR = (13, A_PTR, 6)
B_HDR = (19, B_PTR, 3)

DOWN_TAGS = {
    51: ("set_skin_graphics", 799, 26),
    53: ("set_face_graphics", 807, 26),
    55: ("set_hat_graphics", 815, 26),
    60: ("set_name", 845, 22),
}
ALL_TAGS = (59, 60, 51, 53, 55)
SRC_FILE = b"src/graphwar_remote_event_handler.rs"


def load_pe_meta(path):
    pe = PE(path)
    require(pe.machine == 0x8664, ("Windows x86_64 required", path))
    b = pe.image_base
    text = pe.sec(".text")
    syms = defaultdict(list)
    for name, rva, section, *_ in pe.symbols():
        if section == text["idx"] and name != ".text":
            va = b + text["vaddr"] + rva
            syms[va].append(name)
    s = pe.sec(".pdata")
    pdata = {
        b + lo: (b + lo, b + hi, b + u)
        for lo, hi, u in iter_unpack("<III", pe.read(b + s["vaddr"], s["vsize"] // 12 * 12))
    }

    def pick(sub):
        hits = [p for p, ns in syms.items() if any(sub in n for n in ns)]
        require(len(hits) == 1, ("unique symbol", sub, [hex(h) for h in hits]))
        return hits[0]

    def pick_exact(exact):
        hits = [p for p, ns in syms.items() if exact in ns]
        require(len(hits) == 1, ("exact symbol", exact, [hex(h) for h in hits]))
        return hits[0]

    up = pick("26handle_client_remote_event")
    dn = pick("26handle_server_remote_event")
    panic = pick("4core4cell22panic_already_borrowed")
    resume = pick_exact("_Unwind_Resume")
    dealloc_hits = [
        p
        for p, ns in syms.items()
        if any(n == "__rust_dealloc" or n.endswith("___rust_dealloc") for n in ns)
    ]
    require(len(dealloc_hits) == 1, ("unique dealloc", [hex(h) for h in dealloc_hits]))
    dealloc = dealloc_hits[0]
    personality = pick_exact("rust_eh_personality")
    lookups = {p for p, ns in syms.items() if any("13get_module_wk" in n for n in ns)}
    require(len(lookups) >= 18, ("get_module_wk count", len(lookups)))
    drop_slows = {p for p, ns in syms.items() if any("9drop_slow" in n for n in ns)}
    rc_drops = {
        p
        for p, ns in syms.items()
        if any("alloc..rc..Rc$LT$" in n and "ops..drop..Drop$GT$4drop" in n for n in ns)
    }
    setters = {
        51: pick("23GraphwarGraphicsManager17set_skin_graphics"),
        53: pick("23GraphwarGraphicsManager17set_face_graphics"),
        55: pick("23GraphwarGraphicsManager16set_hat_graphics"),
        60: pick("19GraphwarNameManager8set_name"),
    }
    setters[59] = setters[60]
    add_player = pick("21GraphwarPlayerManager10add_player")

    # Parse PE .pdata -> UNWIND_INFO -> rust_eh_personality -> GCC LSDA for up and dn
    lsda_tables = {}
    fn_bounds = {}
    for entry in (up, dn):
        lo, hi, u = pdata[entry]
        require(lo == entry and hi > lo, ("pdata bounds", hex(entry)))
        h = pe.read(u, 4)
        flags = h[0] >> 3
        codes = h[2]
        require((flags & 3) != 0, ("UNWIND_INFO handler flag", hex(entry), flags))
        end = u + 4 + 4 * ((codes + 1) // 2)
        (handler_rva,) = unpack("<I", pe.read(end, 4))
        require(b + handler_rva == personality, ("personality mismatch", hex(b + handler_rva)))
        tab = end + 4
        rows = parse_lsda(pe.read(tab, 32768), lo, tab)
        require(len(rows) > 50, ("LSDA rows", hex(entry), len(rows)))
        lsda_tables[entry] = rows
        fn_bounds[entry] = (lo, hi)

    return dict(
        pe=pe,
        syms=syms,
        up=up,
        dn=dn,
        panic=panic,
        resume=resume,
        dealloc=dealloc,
        lookups=lookups,
        drop_slows=drop_slows,
        rc_drops=rc_drops,
        setters=setters,
        add_player=add_player,
        lsda=lsda_tables,
        bounds=fn_bounds,
    )


class WinStringHarness:
    def __init__(self, path, role):
        self.path = Path(path)
        self.role = role  # "split" (2.0.60 / current player) or "early" (2.0.50)
        self.meta = load_pe_meta(self.path)
        self.vm = pe_machine(self.meta["pe"])
        self.vm.mem_map(BASE, 0x20000)
        self.vm.mem_write(A_PTR, b"ABCDEF")
        self.vm.mem_write(B_PTR, b"xyz123")
        self.active = False
        self.hooks = [
            self.vm.hook_add(UC_HOOK_CODE, self.on_code),
            self.vm.hook_add(UC_HOOK_MEM_READ, self.on_event_read, begin=EVENT, end=EVENT + 71),
            self.vm.hook_add(UC_HOOK_MEM_WRITE, self.on_rc_write, begin=TARGET_RC, end=TARGET_RC + 23),
            self.vm.hook_add(UC_HOOK_MEM_WRITE, self.on_player_write, begin=PLAYER_RC, end=PLAYER_RC + 23),
        ]
        self.player_head, self.player_slots = self._build_player_table()

    def _build_player_table(self):
        """Populate a 1-entry PlayerManager map (KEY -> CID) using the DLL's own PlayerInfo path."""
        m = self.vm
        # Zero manager and queue areas; pre-allocate a 16-bucket SwissTable at CTRL_BUF
        m.mem_write(PLAYER_RC, bytes(0x200))
        m.mem_write(QUEUE_RC, bytes(0x200))
        m.mem_write(CTRL_BUF - 0x200, bytes(0x400))
        m.mem_write(CTRL_BUF, b"\xff" * 32)  # 16 ctrl bytes + 16 mirror bytes
        m.mem_write(QUEUE_BUF, bytes(16 * 72))
        # QUEUE_RC: RcInner (strong=3, weak=1, borrow=0) + VecDeque(4, QUEUE_BUF, 0, 0) + Vec(4, QUEUE_BUF+0x400, 0) + buffered=0
        m.mem_write(QUEUE_RC, pack("<11Q", 3, 1, 0, 4, QUEUE_BUF, 0, 0, 4, QUEUE_BUF + 0x400, 0, 0))
        # PLAYER_RC: RcInner (strong=2, weak=5, borrow=0) + self_weak + event_queue + modules + HashMap(ctrl, mask, growth_left, items, k0, k1)
        m.mem_write(
            PLAYER_RC,
            pack("<12Q", 2, 5, 0, PLAYER_RC, QUEUE_RC, WEAK, CTRL_BUF, 15, 14, 0, 14, 38),
        )
        # Call add_player(PLAYER_RC + 0x18, KEY, CID) directly!
        self.active = False
        m.mem_write(STACK_TOP, pack("<Q", RET_SENTINEL))
        m.reg_write(x.UC_X86_REG_RSP, STACK_TOP)
        m.reg_write(x.UC_X86_REG_RCX, PLAYER_RC + 0x18)
        m.reg_write(x.UC_X86_REG_RDX, KEY)
        m.reg_write(x.UC_X86_REG_R8, CID)
        m.emu_start(self.meta["add_player"], RET_SENTINEL, count=5000)
        require(m.reg_read(x.UC_X86_REG_RIP) == RET_SENTINEL, "incomplete add_player")
        head = bytes(m.mem_read(PLAYER_RC + 0x30, 48))
        slots = bytes(m.mem_read(CTRL_BUF - 0x80, 0xA0))
        require(slots.count(pack("<II", KEY, CID)) == 1, ("PlayerManager add_player entry", self.path))
        return head, slots

    def _swap_input(self):
        require(not self.swapped, "double swap")
        self.vm.mem_write(EVENT + 8, pack("<4Q", *B_HDR, KEY ^ 1))
        self.swapped = True

    def on_event_read(self, m, kind, addr, size, value, _):
        if not self.active or self.in_unwind:
            return
        off = addr - EVENT
        self.reads.append((off, size, m.reg_read(x.UC_X86_REG_RIP), self.locked))

    def on_rc_write(self, m, kind, addr, size, value, _):
        if not self.active:
            return
        off = addr - TARGET_RC
        pc = m.reg_read(x.UC_X86_REG_RIP)
        if off == 16:
            v = value & MASK
            if v == MASK:
                self.locked = True
                self.events.append(("lock", pc))
                if self.swap_when == "lock":
                    self._swap_input()
            elif v == 0:
                self.events.append(("unlock", pc))
        elif off == 0:
            self.events.append(("rc_target", value & MASK, pc))

    def on_player_write(self, m, kind, addr, size, value, _):
        if not self.active:
            return
        off = addr - PLAYER_RC
        pc = m.reg_read(x.UC_X86_REG_RIP)
        if off == 0:
            self.events.append(("rc_player", value & MASK, pc))

    def on_code(self, m, pc, size, _):
        if not self.active:
            return
        if pc == RET_SENTINEL:
            self.returned = True
            m.emu_stop()
            return
        if pc in self.meta["lookups"]:
            arg = m.reg_read(x.UC_X86_REG_RCX)
            require(arg == WEAK, ("lookup weak arg", hex(arg)))
            self.lookup_count += 1
            if self.tag == 59 and self.lookup_count == 1:
                ret_val = PLAYER_RC
                self.events.append(("lookup_player", pc))
            else:
                ret_val = TARGET_RC
                self.events.append(("lookup_target", pc))
                if self.swap_when == "lookup":
                    self._swap_input()
            ret_pc = unpack("<Q", m.mem_read(m.reg_read(x.UC_X86_REG_RSP), 8))[0]
            m.reg_write(x.UC_X86_REG_RSP, m.reg_read(x.UC_X86_REG_RSP) + 8)
            m.reg_write(x.UC_X86_REG_RAX, ret_val)
            m.reg_write(x.UC_X86_REG_RIP, ret_pc)
            return

        if pc == self.meta["setters"][self.tag]:
            mgr = m.reg_read(x.UC_X86_REG_RCX)
            eid = m.reg_read(x.UC_X86_REG_RDX) & 0xFFFFFFFF
            str_ptr = m.reg_read(x.UC_X86_REG_R8)
            require(mgr == TARGET_RC + 0x18, ("setter manager ptr", hex(mgr)))
            hdr = unpack("<3Q", m.mem_read(str_ptr, 24))
            self.passed = (eid, hdr)
            self.events.append(("setter", pc))
            ret_pc = unpack("<Q", m.mem_read(m.reg_read(x.UC_X86_REG_RSP), 8))[0]
            m.reg_write(x.UC_X86_REG_RSP, m.reg_read(x.UC_X86_REG_RSP) + 8)
            m.reg_write(x.UC_X86_REG_RIP, ret_pc)
            return

        if pc == self.meta["panic"]:
            require(self.busy, ("unexpected panic", hex(pc)))
            loc_ptr = m.reg_read(x.UC_X86_REG_RCX)
            f_ptr, flen, line, col = unpack("<QQII", m.mem_read(loc_ptr, 24))
            fname = bytes(m.mem_read(f_ptr, flen))
            require(fname == SRC_FILE, ("panic file", fname))
            self.panic_loc = (line, col)
            rsp = m.reg_read(x.UC_X86_REG_RSP)
            ret_pc = unpack("<Q", m.mem_read(rsp, 8))[0]
            call_pc = ret_pc - 5
            opcode, disp = unpack("<Bi", m.mem_read(call_pc, 5))
            require(opcode == 0xE8 and ret_pc + disp == pc, ("panic call target", hex(call_pc)))
            lo, hi = self.meta["bounds"][self.entry]
            require(lo <= call_pc < hi, ("call_pc outside fn", hex(call_pc)))
            hits = [
                (rlo, rhi, pad, act)
                for rlo, rhi, pad, act in self.meta["lsda"][self.entry]
                if rlo <= call_pc < rhi
            ]
            require(len(hits) == 1, ("LSDA row match", hex(call_pc), hits))
            _, _, pad, act = hits[0]
            require(act == 0 and lo <= pad < hi, ("LSDA landing pad", hex(pad), act))
            self.panic_site = (call_pc, pad)
            self.events.append(("panic", call_pc, pad))
            # Simulate Win64 SEH/GCC personality unwind into landing pad:
            # Pop the call's return address, pass exception pointer in RAX, selector 0 in RDX.
            m.reg_write(x.UC_X86_REG_RSP, rsp + 8)
            m.reg_write(x.UC_X86_REG_RAX, SYNTHETIC_EXC)
            m.reg_write(x.UC_X86_REG_RDX, 0)
            m.reg_write(x.UC_X86_REG_RIP, pad)
            self.in_unwind = True
            return

        if pc in self.meta["drop_slows"]:
            slot_ptr = m.reg_read(x.UC_X86_REG_RCX)
            rc_ptr = unpack("<Q", m.mem_read(slot_ptr, 8))[0]
            which = (
                "target"
                if rc_ptr == TARGET_RC
                else "player"
                if rc_ptr == PLAYER_RC
                else hex(rc_ptr)
            )
            self.drop_slow_calls.append((which, pc))
            self.events.append(("drop_slow", which, pc))
            ret_pc = unpack("<Q", m.mem_read(m.reg_read(x.UC_X86_REG_RSP), 8))[0]
            m.reg_write(x.UC_X86_REG_RSP, m.reg_read(x.UC_X86_REG_RSP) + 8)
            m.reg_write(x.UC_X86_REG_RIP, ret_pc)
            return

        if pc in self.meta["rc_drops"]:
            slot_ptr = m.reg_read(x.UC_X86_REG_RCX)
            rc_ptr = unpack("<Q", m.mem_read(slot_ptr, 8))[0]
            if rc_ptr in (TARGET_RC, PLAYER_RC):
                strong_now = unpack("<Q", m.mem_read(rc_ptr, 8))[0]
                if strong_now == 1:
                    require(self.role == "early", "expected an observed drop_slow call")
                    which = "target" if rc_ptr == TARGET_RC else "player"
                    m.mem_write(rc_ptr, pack("<Q", 0))
                    self.events.append((f"rc_{which}", 0, pc))
                    self.drop_slow_calls.append(("modeled_" + which, pc))
                    self.events.append(("modeled_rc_drop", which, pc))
                    ret_pc = unpack("<Q", m.mem_read(m.reg_read(x.UC_X86_REG_RSP), 8))[0]
                    m.reg_write(x.UC_X86_REG_RSP, m.reg_read(x.UC_X86_REG_RSP) + 8)
                    m.reg_write(x.UC_X86_REG_RIP, ret_pc)
                    return

        if pc == self.meta["dealloc"]:
            ptr = m.reg_read(x.UC_X86_REG_RCX)
            cap = m.reg_read(x.UC_X86_REG_RDX)
            align = m.reg_read(x.UC_X86_REG_R8)
            self.deallocs.append((ptr, cap, align))
            self.events.append(("dealloc", ptr, cap, align))
            ret_pc = unpack("<Q", m.mem_read(m.reg_read(x.UC_X86_REG_RSP), 8))[0]
            m.reg_write(x.UC_X86_REG_RSP, m.reg_read(x.UC_X86_REG_RSP) + 8)
            m.reg_write(x.UC_X86_REG_RIP, ret_pc)
            return

        if pc == self.meta["resume"]:
            exc = m.reg_read(x.UC_X86_REG_RCX)
            self.resume_exc = exc
            self.events.append(("resume", exc, pc))
            m.emu_stop()
            return

    def run(self, tag, *, header=A_HDR, swap_when=None, busy=False, strong=2, player_strong=2):
        m = self.vm
        self.tag = tag
        self.entry = self.meta["up"] if tag == 59 else self.meta["dn"]
        self.swap_when = swap_when
        self.busy = busy
        self.swapped = False
        self.locked = False
        self.in_unwind = False
        self.returned = False
        self.lookup_count = 0
        self.reads = []
        self.events = []
        self.passed = None
        self.panic_loc = None
        self.panic_site = None
        self.drop_slow_calls = []
        self.deallocs = []
        self.resume_exc = None

        # Write Event (tag 59/60/51/53/55 all have String at +8..+31, entity_id at +32)
        m.mem_write(EVENT, pack("<5Q", HIGH + tag, *header, KEY) + bytes(32))
        m.mem_write(TARGET_RC, pack("<3Q", strong, 2, int(busy)) + bytes(128))
        # Restore populated PlayerManager with requested strong count (weak=2 so inner drop never frees synthetic RcInner)
        m.mem_write(
            PLAYER_RC,
            pack("<3Q3Q", player_strong, 2, 0, 0, QUEUE_RC, 0) + self.player_head,
        )
        m.mem_write(CTRL_BUF - 0x80, self.player_slots)

        m.mem_write(STACK_TOP, pack("<Q", RET_SENTINEL))
        m.reg_write(x.UC_X86_REG_RSP, STACK_TOP)
        if tag == 59:
            # Win64: rcx=connection_id, rdx=&event, r8=&mut stream, r9=&queue, [rsp+0x28]=&modules
            m.reg_write(x.UC_X86_REG_RCX, CID)
            m.reg_write(x.UC_X86_REG_RDX, EVENT)
            m.reg_write(x.UC_X86_REG_R8, STREAM)
            m.reg_write(x.UC_X86_REG_R9, REQ_QUEUE)
            m.mem_write(STACK_TOP + 0x28, pack("<Q", WEAK))
        else:
            # Win64: rcx=&event, rdx=&queue, r8=&modules
            m.reg_write(x.UC_X86_REG_RCX, EVENT)
            m.reg_write(x.UC_X86_REG_RDX, REQ_QUEUE)
            m.reg_write(x.UC_X86_REG_R8, WEAK)

        self.active = True
        try:
            m.emu_start(self.entry, RET_SENTINEL, count=4000)
        finally:
            self.active = False
        if m.reg_read(x.UC_X86_REG_RIP) == RET_SENTINEL:
            self.returned = True

        return dict(
            tag=tag,
            returned=self.returned,
            swapped=self.swapped,
            reads=list(self.reads),
            events=list(self.events),
            passed=self.passed,
            panic_loc=self.panic_loc,
            panic_site=self.panic_site,
            drop_slows=list(self.drop_slow_calls),
            deallocs=list(self.deallocs),
            resume_exc=self.resume_exc,
            target_strong=unpack("<Q", m.mem_read(TARGET_RC, 8))[0],
            target_borrow=unpack("<Q", m.mem_read(TARGET_RC + 16, 8))[0],
            player_strong=unpack("<Q", m.mem_read(PLAYER_RC, 8))[0],
        )

    def close(self):
        for h in self.hooks:
            self.vm.hook_del(h)
        self.vm.mem_unmap(BASE, 0x20000)


def expected_line_col(tag, early):
    if tag == 59:
        return (320 if early else 324, 30)
    _, line, col = DOWN_TAGS[tag]
    return (line - 2 * int(early), col)


def verify_normal(res, role, swap_when):
    tag = res["tag"]
    early = role == "early"
    require(res["returned"] and res["resume_exc"] is None, ("normal return", tag, res))
    require(res["swapped"] == (swap_when is not None), ("swap triggered", tag, swap_when))
    require(res["deallocs"] == [] and res["drop_slows"] == [], ("no unwind cleanup", tag))
    require(res["target_strong"] == 1 and res["target_borrow"] == 0, ("rc/borrow restored", tag))
    if tag == 59:
        require(res["player_strong"] == 1, ("player rc restored", res["player_strong"]))
    want_hdr = B_HDR if (swap_when is not None and tag != 59 and not early) else A_HDR
    require(res["passed"] == (KEY, want_hdr), (role, tag, swap_when, res["passed"], want_hdr))
    if tag != 59:
        pre = [off for off, _, _, locked in res["reads"] if not locked and off != 0]
        post = [off for off, _, _, locked in res["reads"] if locked]
        if early:
            require(pre == [8, 16, 24, 32] and post == [], ("early reads", tag, pre, post))
        else:
            # movupd xmm0, [rax] produces either one 16-byte or two 8-byte hooks on +8..+23
            require(pre == [32, 8, 16], ("split pre reads", tag, pre))
            require(post in ([24, 8], [24, 8, 16]), ("split post reads", tag, post))


def verify_unwind(res, role, *, header, strong, player_strong):
    tag = res["tag"]
    early = role == "early"
    require(not res["returned"] and res["passed"] is None, ("no setter on conflict", tag))
    require(res["swapped"], ("swap occurred before conflict", tag))
    require(res["panic_loc"] == expected_line_col(tag, early), ("panic loc", tag, res["panic_loc"]))
    require(res["resume_exc"] == SYNTHETIC_EXC, ("_Unwind_Resume exc", tag, res["resume_exc"]))
    require(res["target_strong"] == strong - 1, ("target strong dec", tag, res["target_strong"]))
    require(res["target_borrow"] == 1, ("busy borrow untouched", tag, res["target_borrow"]))
    want_ds = []
    if strong == 1:
        want_ds.append("target")
    if tag == 59:
        require(res["player_strong"] == player_strong - 1, ("player strong dec", res["player_strong"]))
        if player_strong == 1:
            want_ds.append("player")
    if early:
        want_ds = ["modeled_" + item for item in want_ds]
    require([w for w, _ in res["drop_slows"]] == want_ds, ("drop_slow order", tag, res["drop_slows"], want_ds))

    cap, ptr, _ = header
    if cap == 0:
        require(res["deallocs"] == [], ("zero-cap no dealloc", tag, res["deallocs"]))
    else:
        # Both split (2.0.60 / player) and early (2.0.50) drop allocation A on conflict!
        require(res["deallocs"] == [(ptr, cap, 1)], ("unwind dealloc A", tag, res["deallocs"]))
    # Check order even for the zero-capacity case.
    actions = [e[0] for e in res["events"]]
    expected = ["panic", "rc_target"]
    if strong == 1:
        expected.append("modeled_rc_drop" if early else "drop_slow")
    if tag == 59:
        expected.append("rc_player")
        if player_strong == 1:
            expected.append("modeled_rc_drop" if early else "drop_slow")
    if cap:
        expected.append("dealloc")
    expected.append("resume")
    require(actions[actions.index("panic"):] == expected, ("cleanup order", actions))



def exercise_dll(path, role):
    h = WinStringHarness(path, role)
    cases = 0
    unwinds = 0
    pads = {}
    sample_unwind = None
    try:
        for tag in ALL_TAGS:
            # 1. Normal without swap
            verify_normal(h.run(tag), role, None)
            cases += 1
            # 2. Normal with swap at lookup
            verify_normal(h.run(tag, swap_when="lookup"), role, "lookup")
            cases += 1
            # 3. Normal with swap at lock (downstream)
            if tag != 59:
                verify_normal(h.run(tag, swap_when="lock"), role, "lock")
                cases += 1
            # 4. Unwind cap=13 len=6 strong=2 (with lookup swap A->B -> must free A!)
            r1 = h.run(tag, header=(13, A_PTR, 6), swap_when="lookup", busy=True, strong=2)
            verify_unwind(r1, role, header=(13, A_PTR, 6), strong=2, player_strong=2)
            pads[tag] = r1["panic_site"]
            if tag == 59:
                sample_unwind = r1
            cases += 1
            unwinds += 1
            # 5. Unwind cap=13 len=0 strong=2 -> still frees A!
            r2 = h.run(tag, header=(13, A_PTR, 0), swap_when="lookup", busy=True, strong=2)
            verify_unwind(r2, role, header=(13, A_PTR, 0), strong=2, player_strong=2)
            cases += 1
            unwinds += 1
            # 6. Unwind cap=0 len=0 strong=2 -> zero dealloc!
            r3 = h.run(tag, header=(0, 1, 0), swap_when="lookup", busy=True, strong=2)
            verify_unwind(r3, role, header=(0, 1, 0), strong=2, player_strong=2)
            cases += 1
            unwinds += 1
            # Last reference. The early control uses a stub at the outer Rc drop entry.
            ps = 1 if tag == 59 else 2
            r4 = h.run(tag, header=(13, A_PTR, 6), swap_when="lookup", busy=True, strong=1, player_strong=ps)
            verify_unwind(r4, role, header=(13, A_PTR, 6), strong=1, player_strong=ps)
            cases += 1
            unwinds += 1
    finally:
        h.close()
    sizes = tuple(len(h.meta["lsda"][h.meta[name]]) for name in ("up", "dn"))
    return cases, unwinds, pads, sample_unwind, sizes


def run_negative_controls(w60_path, w50_path, sample_59):
    rejected = 0
    # 1. Cross-role rejection: w50 as split must fail
    try:
        exercise_dll(w50_path, "split")
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted w50 as split")

    # 2. Cross-role rejection: w60 as early must fail
    try:
        exercise_dll(w60_path, "early")
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted w60 as early")

    # 3. Dealloc B instead of A on unwind must fail
    bad = dict(sample_59, deallocs=[(B_PTR, 19, 1)])
    try:
        verify_unwind(bad, "split", header=(13, A_PTR, 6), strong=2, player_strong=2)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted dealloc B")

    # 4. Missing dealloc on cap=13 len=0 must fail
    bad = dict(sample_59, deallocs=[])
    try:
        verify_unwind(bad, "split", header=(13, A_PTR, 0), strong=2, player_strong=2)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted missing dealloc")

    # 5. Spurious dealloc on cap=0 len=0 must fail
    try:
        verify_unwind(sample_59, "split", header=(0, 1, 0), strong=2, player_strong=2)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted spurious zero-cap dealloc")

    # 6. Wrong _Unwind_Resume exception pointer must fail
    bad = dict(sample_59, resume_exc=0xDEAD)
    try:
        verify_unwind(bad, "split", header=(13, A_PTR, 6), strong=2, player_strong=2)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted corrupted exception object")

    # 7. Swapped Name/Player Rc drop order on tag 59 must fail
    evs = list(sample_59["events"])
    i_t = next(i for i, e in enumerate(evs) if e[0] == "rc_target")
    i_p = next(i for i, e in enumerate(evs) if e[0] == "rc_player")
    evs[i_t], evs[i_p] = evs[i_p], evs[i_t]
    bad = dict(sample_59, events=evs)
    try:
        verify_unwind(bad, "split", header=(13, A_PTR, 6), strong=2, player_strong=2)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted reversed Name/Player drop order")

    # 8. Dealloc before Rc drop must fail
    evs = list(sample_59["events"])
    i_t = next(i for i, e in enumerate(evs) if e[0] == "rc_target")
    i_d = next(i for i, e in enumerate(evs) if e[0] == "dealloc")
    evs[i_t], evs[i_d] = evs[i_d], evs[i_t]
    bad = dict(sample_59, events=evs)
    try:
        verify_unwind(bad, "split", header=(13, A_PTR, 6), strong=2, player_strong=2)
    except ValueError:
        rejected += 1
    else:
        raise AssertionError("accepted dealloc before Rc drop")

    require(rejected == 8, ("expected 8 negative controls", rejected))
    return rejected


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", action="append", default=[], help="Windows player DLL expected to match 2.0.60 split B/A")
    args = p.parse_args()

    rows = releases()
    w60_path = release_path(rows["w60"], RUST)
    w50_path = release_path(rows["w50"], RUST)
    require(sha256(w60_path.read_bytes()).hexdigest() == rows["w60"]["rust_sha256"], "w60 sha256")
    require(sha256(w50_path.read_bytes()).hexdigest() == rows["w50"]["rust_sha256"], "w50 sha256")

    c60, u60, pads60, sample59, sizes60 = exercise_dll(w60_path, "split")
    c50, u50, pads50, _, sizes50 = exercise_dll(w50_path, "early")
    require((sizes50, sizes60) == ((204, 223), (219, 223)), ("original LSDA counts", sizes50, sizes60))
    print(f"  LSDA rows (up, down) w50={sizes50}, w60={sizes60}; w50 last Rc drop modeled")
    seen = {row["rust_sha256"] for row in rows.values() if row["os"] == "windows"}
    total_cases = c60 + c50
    total_unwinds = u60 + u50
    player_count = 0
    for pl in args.player:
        digest = sha256(Path(pl).read_bytes()).hexdigest()
        require(digest not in seen, ("duplicate or original player DLL", pl))
        seen.add(digest)
        cp, up, padsp, _, sizes = exercise_dll(pl, "split")
        total_cases += cp
        total_unwinds += up
        player_count += 1
        print(
            f"  player {Path(pl).name} ({digest[:12]}) LSDA rows (up, down) {sizes}: {cp} cases ({up} cleanups), 59=A/A, 51/53/55/60=B/A, "
            f"pads={ {t: (hex(a), hex(b)) for t, (a, b) in padsp.items()} }"
        )

    neg = run_negative_controls(w60_path, w50_path, sample59) if args.negative else 0
    print(
        f"C-39 Windows LSDA-guided cleanup verified: w60 (59=A/A, 51/53/55/60=B/A) + "
        f"w50 (early A/A control) + {player_count} player DLL(s): "
        f"{total_cases} cases ({total_unwinds} synthetic landing-pad entries), {neg} negative controls rejected"
    )
    print(f"  w60 pads: { {t: (hex(a), hex(b)) for t, (a, b) in pads60.items()} }")


if __name__ == "__main__":
    main()
