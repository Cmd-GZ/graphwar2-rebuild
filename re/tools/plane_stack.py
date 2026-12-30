#!/usr/bin/env python3
"""Trace the plane's BaseMut regions with synthetic Godot handles and team flags.

Run from repository root with PYTHONPATH=re/tools and the local venv. Both
machines execute draw and process. Neither enters the obstacle drawer or Godot.
The player ABI adapter expects an unstripped Linux x86-64 player build.
"""
import argparse
import struct
from collections import Counter
from pathlib import Path
from hashlib import sha256
from unicorn.x86_const import UC_X86_REG_RIP as IP
from linux_oracle import _require as check
from plane_draw_oracle import Shot, WRITE
from plane_oracle import DI, SI, DX, CX, R8, R9, SP, X0, X1, f32
from owner_drop_oracle import player_image
from v2_task_d12_calls import MiniEmu

SIZES = [(750.0, 450.0), (300.0, 90.0)]
FLAGS = [(0x100, 0), (0, 0x1000000), (0x101, 0x1010000)]
RECTS = [(10, 30, 40, 60), (15, 12, 25, 37)]
DRAW = "begin clone size overview canvas end size overview lines begin border end begin clone end comets".split()
OLD_DRAW = "size overview clone canvas size overview lines border comets".split()
DIRTY = "begin redraw end overview begin clone end clone rect clone rect".split()
OLD_DIRTY = "begin redraw end overview clone rect rect".split()
EMPTY = "begin redraw end".split()


def words(*items):
    return struct.pack("<" + "Q" * len(items), *items)


class Trace:
    def __init__(self, vm, native=False):
        self.vm = vm
        self.native = native
        self.overview_calls = Counter()
        self.queue = vm.alloc(32)
        vm.wr(self.queue, b"".join(struct.pack("<4i", *r) for r in RECTS))

    def start(self, flags, drawing, dirty=False):
        self.events, self.outputs = [], []
        self.flags = iter(flags)
        self.sizes = iter(SIZES)
        self.drawing = drawing
        self.guard = None
        self.i = 0
        self.vm.wr(self.vm.scene + 80, words(2, self.queue, 2 if dirty else 0))

    def event(self, name, borrow=None):
        if borrow is None:
            borrow = WRITE if self.drawing else 1
        check(self.vm.rq(self.vm.owner + 16) == borrow, (name, borrow, self.events))
        self.events.append(name)

    def begin(self, u):
        check(self.guard is None and u.reg_read(SI) == self.vm.scene)
        self.guard = u.reg_read(DI)
        self.event("begin", 0 if not self.events and not self.drawing else None)
        self.vm.wr(self.guard, words(0, 0, 0, 1, 2))

    def end(self, u):
        check(self.guard == u.reg_read(DI), (self.events, self.guard))
        self.event("end", 0 if self.events[-1] == "redraw" else None)
        self.guard = None

    def check_rtti(self, u):
        if self.vm.rq(self.vm.owner + 16) and u.reg_read(DX) == 5:
            check(self.vm.rd(u.reg_read(SI), 5) == b"clone")
            self.event("clone")

    def size(self, u):
        self.event("size")
        x, y = next(self.sizes)
        u.reg_write(X0, f32(x))
        u.reg_write(X1, f32(y))

    def overview(self, u, *, modules=False):
        m = self.vm
        client = m.owner + 0x1f8
        expected = m.rq(client + 0x40) + 16 if modules else client
        check(u.reg_read(DI) == expected, ("overview", hex(u.reg_read(DI)), hex(expected)))
        ret = m.rq(u.reg_read(SP))
        self.overview_calls[(u.reg_read(IP), ret)] += 1
        self.event("overview")
        return next(self.flags)

    def canvas(self, u):
        self.event("canvas")
        self.outputs.append(tuple(u.reg_read(X0 + i) & 0xffffffff for i in range(5)))

    def lines(self, u):
        self.event("lines")
        self.outputs.append(tuple(u.reg_read(X0 + i) & 0xffffffff for i in range(3))
                            + (u.reg_read(SI) & 1,))

    def comets(self, u):
        self.event("comets")
        check(self.guard is None)
        check([self.vm.rq(m + 16) for m in self.vm.managers] == [1, 1, 1, 1, 0])

    def rect(self, u):
        m = self.vm
        ptr = self.queue + self.i * 16
        regs = [u.reg_read(r) for r in (SI, DX, CX, R8, R9)]
        if self.native or regs[3] == ptr:
            parent1, parent2, client, rect, mirror = regs
        else:
            parent, client, rect, mirror, _ = regs
            parent1, parent2 = struct.unpack("<QQ", m.rd(parent, 16))
        self.check_rect(u.reg_read(DI), parent1, parent2, client, rect, mirror)

    def check_rect(self, drawer, parent1, parent2, client, rect, mirror):
        self.event("rect")
        m = self.vm
        check(drawer == m.scene and self.guard is None)
        check(m.rq(m.scene + 96) == 2)
        args = parent1, parent2, client, rect
        check(args == (1, 2, m.owner + 0x1f8, self.queue + self.i * 16), args)
        self.outputs.append((rect - self.queue, mirror & 1))
        self.i += 1

    def finish(self):
        m = self.vm
        check(self.guard is None and m.rq(m.owner + 16) == 0)
        check(m.rq(m.scene + 96) == 0 and m.rq(m.scene + 88) == self.queue)
        check(all(m.rq(p + 16) == 0 for p in m.managers))
        return self.events, self.outputs


def original():
    m = Shot()
    m.draw_frame(100, 3, 0, remove=True)
    t = Trace(m, True)
    m.traces.pop(0x4be6e0)
    for a, f in [(0x4b1490, t.begin), (0x47fb90, t.end),
                 (0x4066c0, t.check_rtti), (0x4be6e0, t.overview),
                 (m.rq(0x9bb000), t.size), (m.rq(0x9bc018), t.canvas),
                 (m.rq(0x9bc028), lambda u: t.event("border")),
                 (m.rq(0x9baa60), lambda u: t.event("redraw", 0)),
                 (0x499050, t.lines), (0x4993c0, t.comets), (0x3ee190, t.rect)]:
        m.hook(a, f)
    def execute(drawing):
        m.invoke(0x4b5df0 if drawing else 0x4b83f0, m.scene)
    return t, execute


def inline_layout(m, process, end):
    """Find the inlined drawer boundary, iterator step and live argument locations."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_OP_MEM, X86_REG_RSP
    from unicorn import x86_const

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(m.rd(process, end - process), process))
    text = [f"{ins.mnemonic} {ins.op_str}" for ins in code]

    def find(*prefix):
        hits = [i for i in range(len(code) - len(prefix) + 1)
                if all(text[i + j].startswith(p) for j, p in enumerate(prefix))]
        check(len(hits) == 1, ("inline update", prefix, hits))
        return hits[0]

    def slot(i, operand):
        op = code[i].operands[operand]
        mem = op.mem
        check(op.type == X86_OP_MEM and mem.base == X86_REG_RSP and not mem.index, text[i])
        return mem.disp

    # The parent stored just before texture/sprite tests feeds get_size.
    # The recording build reloads a saved register between the second test
    # and branch. MOV preserves the flags, but the target and stack still matter.
    shapes = []
    for i in range(2, len(code) - 6):
        if (text[i].startswith("cmp ") and text[i + 1].startswith("je ")
                and text[i + 2].startswith("cmp byte ptr [r")):
            branch = i + 3 + int(text[i + 3].startswith("mov r13, qword ptr [rsp"))
            if (text[branch].startswith("je ") and text[branch + 1] == "mov edx, 0xa"
                    and text[branch + 2].startswith("lea rdi, [rsp")):
                shapes.append((i, branch))
    check(len(shapes) == 1, ("parent and texture tests", shapes))
    tag, branch = shapes[0]
    reload_r13 = branch != tag + 3
    base = code[tag].reg_name(code[tag].operands[0].mem.base)
    check(text[tag] in (f"cmp byte ptr [{base}], 0", f"cmp qword ptr [{base}], 0")
          and text[tag + 2] == f"cmp byte ptr [{base} + 0x18], 0")
    drawer = getattr(x86_const, "UC_X86_REG_" + base.upper())
    parent = slot(branch + 2, 1)
    check(slot(tag - 2, 0) == parent and slot(tag - 1, 0) == parent + 8)

    # Read the scale selector and the Rc base used to access client.modules.
    flip = find("cmp byte ptr [rsp", "jne ", "movss dword ptr [rsp")
    check(text[flip].endswith("], 0"))
    # Some builds load the module Rc once before testing the texture.
    # Others load it separately in the two branches.
    hoisted = text[tag - 3] == "mov r15, qword ptr [rax + 0x238]"
    if hoisted:
        check(not reload_r13)
        owner = tag - 4
        check(text[owner].startswith("mov rax, qword ptr [rsp"))
        check([i for i, op in enumerate(text) if op.endswith("[rax + 0x238]")] == [owner + 1])
        reads = [i for i, op in enumerate(text) if op == "mov rax, qword ptr [r15 + 0x10]"]
        check(len(reads) == 2, ("inline module reads", reads))
        warm, cold = reads
        check(code[tag + 1].operands[0].imm in {op.address for op in code[warm + 1:cold]})
        for i in reads:
            check(text[i + 5:i + 7] == ["mov qword ptr [r15 + 0x10], rax", "lea rdi, [r15 + 0x18]"])
            check(text[i + 7].startswith("call 0x"))
        check(text[warm + 7] == text[cold + 7], "inconsistent module calls")
    else:
        owners = [i - 1 for i, op in enumerate(text) if op.endswith("[rax + 0x238]")]
        check(len(owners) == 2 and all(text[i].startswith("mov rax, qword ptr [rsp") for i in owners))
        warm, cold = owners
        check(slot(warm, 1) == slot(cold, 1))
        owner = warm
        if reload_r13:
            check(base == "r15" and slot(tag + 3, 1) + 8 == parent)
            check(code[tag + 1].operands[0].imm in {op.address for op in code[warm + 1:cold]})
            for i, reg in zip(owners, ("rbx", "r14"), strict=True):
                check(text[i + 1:i + 4] == [f"mov {reg}, qword ptr [rax + 0x238]",
                      f"mov rax, qword ptr [{reg} + 0x10]", "cmp rax, r12"])
                check(text[i + 4].startswith("jae ") and text[i + 5:i + 8] == [
                      "inc rax", f"mov qword ptr [{reg} + 0x10], rax", f"lea rdi, [{reg} + 0x18]"])
                check(text[i + 8].startswith("call 0x") and
                      f"dec qword ptr [{reg} + 0x10]" in text[i + 9:i + 13])
            check(text[warm + 8] == text[cold + 8], "inconsistent module calls")
        else:
            check(all(text[i + 1] == "mov rbx, qword ptr [rax + 0x238]" for i in owners))
    check(tag < flip < warm < cold and code[branch].operands[0].imm == code[warm].address)
    backend = slot(owner, 1)

    # Follow Vec::iter from ptr + (len << 4) to the common clear on exhaustion.
    length = find(f"mov rcx, qword ptr [{base} + 0x60]", "test rcx, rcx", "je ", "mov rax, rcx")
    clear = find(f"mov qword ptr [{base} + 0x60], 0")
    check(text[clear] == f"mov qword ptr [{base} + 0x60], 0" and cold < clear)
    starts = [i for i in range(length + 4, tag)
              if text[i].endswith(f", qword ptr [{base} + 0x58]") and text[i + 1] == "shl rax, 4"]
    check(len(starts) == 1, ("rectangle iterator", starts))
    ptr = starts[0]
    reg = code[ptr].reg_name(code[ptr].operands[0].reg)
    check(text[ptr] == f"mov {reg}, qword ptr [{base} + 0x58]")
    done = code[length + 2].operands[0].imm
    if done != code[clear].address:
        # The cleanup may first reload the Rc and its borrow counter.
        borrow = "rcx" if hoisted or reload_r13 else "rdi"
        check(done == code[clear - 2].address
              and text[clear - 2].startswith("mov rax, qword ptr [rsp")
              and text[clear - 1].startswith(f"mov {borrow}, qword ptr [rsp")
              and slot(clear - 1, 1) == backend
              and slot(clear - 2, 1) != slot(clear - 1, 1)
              and text[clear + 1:clear + 3] == [f"dec qword ptr [{borrow} + 0x10]", "dec qword ptr [rax]"],
              "unrecognized queue cleanup")

    # LLVM either spills the cursor across calls or keeps it in a callee-saved register.
    spilled = text[ptr + 2].startswith("mov qword ptr [rsp")
    if spilled:
        offset = slot(ptr + 2, 0)
        check(text[ptr + 2].endswith(f"], {reg}"))
        step = find("mov rax, qword ptr [rsp", "add rax, 0x10", "mov qword ptr [rsp",
                    "cmp rax, qword ptr [rsp", "je ")
        check(text[step + 1] == "add rax, 0x10")
        check(text[step + 2].endswith("], rax") and offset == slot(step, 1) == slot(step + 2, 0))
        compare = step + 3

        def cursor(u, sp):
            return m.rq(sp + offset)
    else:
        step = find(f"add {reg}, 0x10", f"cmp {reg}, qword ptr [rsp", "je ")
        check(text[step] == f"add {reg}, 0x10" and reg in ("rbx", "rbp", "r12", "r13", "r14", "r15"))
        compare = step + 1
        register = getattr(x86_const, "UC_X86_REG_" + reg.upper())

        def cursor(u, sp):
            return u.reg_read(register)

    add = ptr + 2 + int(spilled)
    check(text[add] == f"add rax, {reg}" and text[add + 1].endswith("], rax"))
    check(text[add + 1].startswith("mov qword ptr [rsp") and slot(add + 1, 0) == slot(compare, 1))
    check(add + 1 < step < compare + 2 < tag)
    check(code[compare + 1].operands[0].imm == done, "iterator must reach the same cleanup")
    check(f"jmp {code[compare + 2].address:#x}" in text[add + 2:step])
    check(f"jmp {code[step].address:#x}" in text[cold:clear])

    # A spilled pointer need not come back in its original register.
    start = warm
    if spilled:
        reloads = [i for i in range(warm, cold)
                   if text[i].startswith("mov r") and ", qword ptr [rsp" in text[i]
                   and slot(i, 1) == offset]
        check(len(reloads) == 1, ("rectangle reload", reloads))
        reload = reloads[0]
        reg = code[reload].reg_name(code[reload].operands[0].reg)
        check(text[reload].startswith(f"mov {reg}, qword ptr [rsp"))
        start = reload + 1

    # Only count loads while the cursor is live. A 32-bit write (e.g. to
    # EAX) also kills the pointer held in the corresponding 64-bit register.
    fields = []
    short = "e" + reg[1:] if reg[1].isalpha() else reg + "d"
    for i in range(start, cold):
        ins = code[i]
        if ins.mnemonic == "mov":
            for op in ins.operands[1:]:
                if (op.type == X86_OP_MEM and op.size == 4 and not op.mem.index
                        and ins.reg_name(op.mem.base) == reg):
                    fields.append((i, op.mem.disp))
        if len(fields) == 4:
            break
        changed = {ins.reg_name(r) for r in ins.regs_access()[1]}
        check(not {reg, short} & changed, ("rectangle cursor overwritten", text[i]))
    check([off for _, off in fields] == [0, 4, 8, 12], ("rectangle fields", fields))
    check(fields[1][0] == fields[0][0] + 1, "rectangle x/y loads")
    if spilled:
        check(fields[0][0] == start, "rectangle load after reload")
    def current(u, sp):
        if hoisted:
            check(u.reg_read(x86_const.UC_X86_REG_R15) == m.rq(m.rq(sp + backend) + 0x238),
                  "stale module pointer at texture test")
        return cursor(u, sp)

    return code[tag].address, code[step].address, drawer, parent, backend, current, slot(flip, 0)


def inline_update(t, process, end):
    """Trap the texture test and resume at the real iterator increment."""
    from unicorn import UC_HOOK_CODE

    m = t.vm
    entry, step, drawer, parent, backend, cursor, mirror = inline_layout(m, process, end)

    def enter(u, pc, size, data):
        sp = u.reg_read(SP)
        flip = m.rd(sp + mirror, 1)[0]
        check(flip in (0, 1))
        t.check_rect(u.reg_read(drawer), m.rq(sp + parent), m.rq(sp + parent + 8),
                     m.rq(sp + backend) + 0x1f8, cursor(u, sp), flip)
        u.reg_write(IP, step)

    print(f"inline update {entry:#x} -> {step:#x}")
    m.uc.hook_add(UC_HOOK_CODE, enter, begin=entry, end=entry)


def inline_lines(t, one, locate, symbols):
    """Probe the inlined transforms and comet loop through one empty Line2D."""
    m = t.vm
    # Keep a single cached line. Its synthetic active ID loses the points
    # lookup before draw, so the guest retains the line without updating it.
    ctrl = m.alloc(4 * 48 + 32) + 4 * 48
    m.wr(ctrl, (b"\0" + b"\xff" * 15) * 2)
    m.wr(ctrl - 48, words(210, 17, 117, 0, 0, 0))
    m.wr(m.scene + 128, words(ctrl, 3, 2, 1))
    m.wr(m.managers[0] + 48, words(m.alloc(80)))
    allocated, ops = set(), []

    def alloc():
        ptr = m.alloc(16)
        allocated.add(ptr)
        return ptr

    def new(u):
        check((u.reg_read(DI), u.reg_read(SI)) == (16, 4), "line ID allocation")
        return alloc()

    def free(u):
        check((u.reg_read(SI), u.reg_read(DX)) == (16, 4), "line ID release")
        allocated.remove(u.reg_read(DI))

    def active(u):
        check(u.reg_read(SI) == m.managers[0] + 24)
        ptr = alloc()
        m.wr(ptr, struct.pack("<I", 210))
        m.wr(u.reg_read(DI), words(4, ptr, 1))

    def observe(u, step):
        check(step == len(ops) and u.reg_read(DI) == ctrl - 40, ("line call", step, ops))
        x, y = (u.reg_read(r) & 0xffffffff for r in (X0, X1))
        if step == 0:
            t.event("lines")
            ops.append((x, y))
        elif step == 1:
            check(x == f32(0.125))
            ops.append(x)
        elif step == 2:
            check(y == (x | 0x80000000), "line scale")
            t.outputs.append((*ops[0], x & 0x7fffffff, x >> 31))
            ops.append(y)
        elif step == 3:
            check(u.reg_read(SI) == 2)
            ops.append(2)
        else:
            check(not allocated)
            t.comets(u)
            ops.clear()
            return 0

    [alloc_pc] = {a for a, n in symbols if n == "__rustc::__rust_alloc"}
    m.hooks[alloc_pc] = new
    m.hooks[one("__rustc::__rust_dealloc")] = free
    m.hooks[one("::GraphwarFunctionManager>::get_active_functions_on_tick")] = active
    for pc in locate("::Line2D>>::check_rtti"):
        m.hooks[pc] = lambda u: check(u.reg_read(DI) == ctrl - 40)
    for step, key in enumerate(("::Node2D>::set_position", "::Line2D>::set_width",
                                "::Node2D>::set_scale", "::Line2D>::set_joint_mode",
                                "::Line2D>::get_point_count")):
        m.hooks[one(key)] = lambda u, step=step: observe(u, step)


def player(path):
    image, symbols = player_image(path)
    print("player", sha256(image.data).hexdigest())
    m = MiniEmu(image)
    m.rd = lambda p, n: bytes(m.uc.mem_read(p, n))
    m.rq = lambda p: int.from_bytes(m.rd(p, 8), "little")
    m.wr = m.uc.mem_write
    m.scene, m.owner, container = m.alloc(0x200), m.alloc(0x300), m.alloc(72)
    m.managers = [m.alloc(128) for _ in range(5)]
    axis, guard = m.alloc(64), m.alloc(64)
    state = guard + 16
    m.wr(guard, bytes(64))
    bindings = 0

    def axis_mut(u):
        nonlocal bindings
        check(m.rd(state, 25) == bytes(25), "axis already borrowed")
        # One accessible mutable borrow and its guard's depth snapshot.
        # Let the linked godot-cell return its own Result from decrement_mut.
        m.wr(state, words(0, 1, 0))
        m.wr(u.reg_read(DI), words(guard, axis, 1))
        bindings += 1
    m.wr(m.scene + 112, words(1, 2))
    ctrl = m.alloc(16)
    m.wr(ctrl, b"\xff" * 16)
    m.wr(m.scene + 128, words(ctrl))
    m.wr(m.owner + 0x1f8, words(1))
    m.wr(m.owner + 0x238, words(container))
    for p in (m.owner, container, *m.managers):
        m.wr(p, words(1, 1, 0))
    t = Trace(m)

    def locate(*parts):
        return {pc for pc, n in symbols if "::{closure#" not in n and not n.endswith("_no_fade") and all(s in n for s in parts)}

    def one(*parts):
        pcs = locate(*parts)
        check(len(pcs) == 1, (parts, pcs))
        return pcs.pop()

    def claim(addr):
        m.wr(addr, words(m.rq(addr) + 1))
        return addr

    def weak(u):
        u.reg_write(DX, 2)
        return 1

    p = "::GraphwarPlane"
    draw = one(p + " as ", "::IControl>::draw")
    process = one(p + " as ", "::IControl>::process")
    # Either side of the wrapper can be inlined. Hook only actual entries,
    # checking &RefCell<GraphwarModuleContainer> vs Option<&GraphwarGameClient>.
    modules = locate("::GraphwarDrawUtil>::from_modules")
    clients = locate("::GraphwarDrawUtil>::get_team_overview")
    check(modules or clients, "missing GraphwarDrawUtil overview entry")
    check(len(modules) <= 1 and len(clients) <= 1 and not modules & clients, (modules, clients))
    for pc in modules:
        m.hooks[pc] = lambda u: t.overview(u, modules=True)
    for pc in clients:
        m.hooks[pc] = t.overview
    for parts, f in [
        ((p + " as ", "::WithBaseField>::base_mut"), t.begin),
        (("::InaccessibleGuard<", p + "> as ", "::drop"), t.end),
        (("::InitTracker>::assert_constructed",), lambda u: 0),
        (("::Control>>::from_obj_sys_weak",), weak),
        (("::Control>::get_size",), t.size),
        (("::CanvasItem>::draw_set_transform_full",), t.canvas),
        (("::CanvasItem>::draw_rect_full",), lambda u: t.event("border")),
        (("::CanvasItem>::queue_redraw",), lambda u: t.event("redraw", 0)),
        (("::GraphwarTickHandler>::get_fractional_tick",), lambda u: 0),
        (("::GraphwarFunctionManager>::get_active_functions_on_tick",),
         lambda u: m.wr(u.reg_read(DI), words(0, 4, 0))),
        (("::AxisDrawer>>::bind_mut",), axis_mut),
    ]:
        m.hooks[one(*parts)] = f
    if locate(p + ">::live_backend"):
        m.hooks[one(p + ">::live_backend")] = lambda u: claim(m.owner)
    else:
        from plane_root import install_plane_root
        install_plane_root(m, symbols)
    if locate("::FunctionDrawer>::update_transform") or locate("::FunctionDrawer>::draw"):
        m.hooks[one("::FunctionDrawer>::update_transform")] = t.lines
        m.hooks[one("::FunctionDrawer>::draw")] = t.comets
    else:
        inline_lines(t, one, locate, symbols)
    update = "::ObstacleDrawer>::update"
    if locate(update):
        m.hooks[one(update)] = t.rect
    else:
        inline_update(t, process, min(pc for pc, _ in symbols if pc > process))
    for a in locate("::Control>>::check_rtti"):
        m.hooks[a] = t.check_rtti
    for a in locate("::Control>>::cast::<", p + ">"):
        m.hooks[a] = lambda u: 0
    for a in locate(p + ">>::owned_cast::<", "::Control>"):
        m.hooks[a] = lambda u: m.wr(u.reg_read(DI), words(0, 1, 2))
    for name, addr in zip(("FunctionManager", "SoldierManager", "ColorManager", "TickHandler",
                           "ModeManager"), m.managers):
        m.hooks[one("::GraphwarModuleContainer>::get_module::<", "::Graphwar" + name + ">")] = (
            lambda u, addr=addr: claim(addr))

    def execute(drawing):
        before = bindings
        sp = m.STACK_BASE + m.STACK_SIZE - 0x2008
        m.wr(sp, words(m.RET_SENTINEL))
        m.uc.reg_write(SP, sp)
        m.uc.reg_write(DI, m.scene)
        m.uc.emu_start(draw if drawing else process, m.RET_SENTINEL, count=100_000)
        check(m.uc.reg_read(IP) == m.RET_SENTINEL, hex(m.uc.reg_read(IP)))
        check(bindings == before + int(drawing), ("axis binds", drawing, bindings - before))
        check(m.rd(state, 25) == bytes(25), "axis borrow not released")
        check(m.rq(m.owner) == 1 and all(m.rq(a) == 1 for a in m.managers))
    return t, execute


def run(machine, previous):
    t, execute = machine
    t.overview_calls.clear()
    samples = []
    for drawing, dirty, expected in [(True, False, OLD_DRAW if previous else DRAW),
                                     (False, True, OLD_DIRTY if previous else DIRTY),
                                     (False, False, EMPTY)]:
        for i, flags in enumerate(FLAGS if drawing or dirty else [(0, 0)]):
            t.start(flags, drawing, dirty)
            execute(drawing)
            events, results = t.finish()
            if i == 0:
                print(" ".join(events))
            check(events == expected, (events, expected))
            if drawing:
                values = [tuple(map(f32, (375, 225, 0, -15 if i == 0 else 15, -15))),
                          tuple(map(f32, (150, 45, 6))) + (int(i == 1),)]
            else:
                values = [(0, int(i == 0)), (16, int(i == 0))] if dirty else []
            check(results == values, (results, values))
            samples.append(results)
    calls = [f"{pc:#x}/{ret:#x} x{count}" for (pc, ret), count in t.overview_calls.items()]
    print("overview (entry/return x count)", *calls)
    check(sum(t.overview_calls.values()) == 3 * len(FLAGS), t.overview_calls)
    return samples


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    truth = run(original(), False)
    if args.previous:
        check(run(player(args.previous), True) == truth)
    check(run(player(args.player), False) == truth)
    print("OK: 3 connected draw frames, 3 two-rectangle flushes and 1 empty redraw per image")
