"""Locate the optimized Linux player's remote join and recorder boundaries.

Older builds use a generic backend method. When both copies are inlined,
the wrappers still call the same network_client FnOnce shim as local joins.
"""

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn.x86_const import UC_X86_REG_R14 as R14

from linux_oracle import _require as check
from player_machine import DI, IP

BACKEND = "<gw2_rebuild::graphwar_backend::GraphwarBackend>"
REMOTE = f"{BACKEND}::start_client_to_remote_server"
INJECTED = f"{REMOTE}::<{BACKEND}::network_client>"
CALL_ONCE = (
    "<<gw2_rebuild::graphwar_backend::GraphwarBackend>::network_client as core::ops::function::"
    "FnOnce<(core::net::socket_addr::SocketAddr, alloc::rc::Rc<core::cell::RefCell<"
    "gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig>>)>>::call_once"
)
COMMAND = "::CommandBusHost>::on_start_client_to_remote_server"
ROW = "::GraphwarRootNode>::process_join_button_pressed"
WRITER = "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::new"


def decode(m, route):
    end = min(pc for pc, _ in m.symbols if pc > route)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(m.rd(route, end - route), route))
    calls = {}
    for i, ins in enumerate(code):
        if ins.mnemonic != "call":
            continue
        arg = ins.operands[0]
        target = None
        if arg.type == X86_OP_IMM:
            target = arg.imm
        elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            slot = ins.address + ins.size + arg.mem.disp
            target = m.relative_slots.get(slot)
            if target is not None:
                check(m.rq(slot) == target, ("changed relocation", hex(slot)))
        calls[i] = target
    return code, calls


def standalone(m):
    hits = {(pc, n) for pc, n in m.symbols if n in (REMOTE, INJECTED)}
    check(len(hits) <= 1, ("ambiguous remote route", hits))
    return hits.pop()[0] if hits else None


def inline_root_borrow(m, process):
    """Find the sole mutable borrow before the room row hands off a join."""
    _, calls = decode(m, process)
    routes = {pc for pc, name in m.symbols if name.endswith(ROW)}
    if (backend := standalone(m)) is not None:
        routes.add(backend)
    borrows = {
        pc
        for pc, name in m.symbols
        if "godot_cell::cell::GdCellInner<" in name and name.endswith(">>::borrow_mut")
    }
    sites = []
    for target in calls.values():
        if target in routes:
            break
        if target in borrows:
            sites.append(target)
    else:
        raise ValueError("missing join call")
    check(len(sites) == 1, ("root mutable borrow", sites))
    return sites[0]


def inline(m, wrapper):
    """Recognize the borrow, client factory, drop, resubscription and release."""
    check(wrapper in (COMMAND, ROW), ("remote caller", wrapper))
    code, calls = decode(m, m.pick(wrapper))
    shim = m.one(CALL_ONCE)
    drop = m.pick(
        "::drop_glue::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>"
    )
    resub = m.pick("::GraphwarBackend>::resubscribe_to_events")
    offset = 0x1668 if any(n == WRITER for _, n in m.symbols) else 0x168
    ops = [(ins.mnemonic, ins.op_str) for ins in code]
    check(
        ops[3:5]
        == [
            ("mov", f"r14, qword ptr [rdi + {offset:#x}]"),
            ("cmp", "qword ptr [r14 + 0x10], 0"),
        ],
        ("backend root", wrapper),
    )
    check(
        ops[5][0] == "jne"
        and ops[6:9]
        == [
            ("mov", "qword ptr [r14 + 0x10], 0xffffffffffffffff"),
            ("mov", "rdx, qword ptr [r14 + 0x1e8]"),
            ("inc", "qword ptr [rdx]"),
        ],
        "backend borrow or config",
    )
    check(list(calls.values())[:3] == [shim, drop, resub], ("remote targets", calls))
    make, _, subscribe = list(calls)[:3]
    check(
        ops[9][0] == "je"
        and ops[10:make]
        == [
            ("movups", "xmm0, xmmword ptr [rsi]"),
            ("movups", "xmm1, xmmword ptr [rsi + 0x10]"),
            ("movaps", "xmmword ptr [rsp + 0x60], xmm1"),
            ("movaps", "xmmword ptr [rsp + 0x50], xmm0"),
            ("mov", "qword ptr [rsp + 0x70], rdx"),
            ("lea", "rdi, [rsp + 8]"),
            ("lea", "rsi, [rsp + 0x50]"),
        ],
        "address handoff",
    )
    check(ops[make + 1] == ("lea", "rbx, [r14 + 0x1f8]"), "client slot")
    check(("lea", "rdi, [r14 + 0x18]") in ops[make:subscribe], "backend receiver")
    check(ops[subscribe + 1] == ("inc", "qword ptr [r14 + 0x10]"), "backend release")
    return shim, code[7].address, code[subscribe + 1].address


def recorder(m):
    route = standalone(m)
    return route if route is not None else inline(m, COMMAND)[0]


def hook_remote(m, wrapper, backend, callback):
    """Stub only the body of the backend operation. Keep borrow/release live."""
    route = standalone(m)
    if route is not None:
        m.hook(route, callback)
        return

    _, start, end = inline(m, wrapper)

    def visit(u, *_):
        check(u.reg_read(DI) == m.root and u.reg_read(R14) == backend, "wrong backend")
        check(m.rq(backend + 16) == 2**64 - 1, "missing backend borrow")
        # RSI still holds the address. The receiver is implicit in R14 here.
        callback(u, u.reg_read(R14) + 24)
        u.reg_write(IP, end)

    m.watch(start, visit)
