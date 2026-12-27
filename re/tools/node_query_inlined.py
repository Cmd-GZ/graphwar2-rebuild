"""Identify nine inlined Linux shop queries by their own unwrap branches.

Optimized players can inline load_items, lock, unlock and pending. Keep the actual
query sites and names. Only replace the four missing caller names once all
nine call edges, visibility arguments and source locations are verified.
"""

from node_query_sites import X86, edges, literal
from replay_owner import eq

ROOT = "graphwar_root_node::GraphwarRootNode::"
PLAYER = "graphwar_player_screen_control::GraphwarPlayerScreenControl::"


def check_unwrap(m, edge, source, method, fragment, location=None):
    """The None edge supplies a source location to Option::unwrap_failed."""
    ins = X86.disasm_lite(m.rd(edge.site, 32), edge.site)
    eq(next(ins)[2], "call")
    _, _, cmp, tag = next(ins)
    eq((cmp, tag.startswith("dword ptr [rsp + "), tag.endswith("], 1")), ("cmp", True, True))
    _, _, op, target = next(ins)
    eq(op, "jne")
    fail = int(target, 0)
    if location is None:
        eq(m.rd(fail, 3), b"\x48\x8d\x3d")  # lea rdi, [rip + disp]
        load, pc = fail, fail + 7
    else:
        # Three saved Locations reach the same unwrap branch. Some builds
        # keep the loader on the stack, with no reload on this failure path.
        (load, end), restore = location
        first, second = list(X86.disasm_lite(m.rd(fail, 16), fail))[:2]
        saved = {b"\x48\x8d\x1d": "rbx", b"\x4c\x8d\x35": "r14"}[m.rd(load, 3)]
        eq(end - load, 7)
        eq(first[2:], ("mov", f"rdi, {saved}"))
        if restore is None:
            pc = second[0]
        else:
            eq(second[2:], ("mov", restore))
            pc = second[0] + second[1]
    p = load + 7 + int.from_bytes(m.rd(load + 3, 4), "little", signed=True)
    eq(m.rd(m.rq(p), m.rq(p + 8)), b"src/graphwar_player_screen_control.rs")
    line, col = m.u32(p + 16), m.u32(p + 20)
    text = source[line - 1]
    eq(text.strip(), fragment + ".unwrap();")
    eq(text.index("unwrap()") + 1, col)
    header = next(s for s in reversed(source[:line]) if " fn " in s)
    eq(f" fn {method}<" in header, True)
    _, _, op, arg = next(X86.disasm_lite(m.rd(pc, 8), pc))
    if op == "jmp":
        pc = int(arg, 0)
    eq(m.rd(pc, 2), b"\xff\x15")
    target = m.rq(pc + 6 + int.from_bytes(m.rd(pc + 2, 4), "little", signed=True))
    eq(target, m.pick("core::option::unwrap_failed"))
    print(f"inline {method} at {edge.site:#x}, None at {fail:#x}, unwrap {line}:{col}")


def inline_grid(m, source):
    lines = source.with_name("graphwar_player_screen_control.rs").read_text().splitlines()
    for name in ("lock", "pending", "unlock", "load_items"):
        eq(any(f"::GraphwarPlayerScreenControl>::{name}::<" in s for _, s in m.symbols), False)
    entries = {ty: pc for pc, ty in m.entries.items()}
    ctrl = entries["Control"]
    visible = m.pick("::CanvasItem>::set_visible")
    new = m.pick("::GraphwarPlayerScreenControl>::new")
    (refresh,) = {
        pc
        for pc, n in m.symbols
        if "::GraphwarPlayerScreenControl>::update_buttons_background::<" in n
    }
    (ready,) = {
        pc for pc, n in m.symbols if "::GraphwarRootNode as " in n and n.endswith("::INode>::ready")
    }
    queries = dict(m.queries)

    def calls(addr, expected):
        end = min(pc for pc, _ in m.symbols if pc > addr)
        found = list(
            edges(m.rd(addr, end - addr), addr, [addr, end], set(expected), m.relative_slots)
        )
        eq([(e.op, e.target) for e in found], [("call", pc) for pc in expected])
        return found

    def move(outer, inner, ty, edge):
        ((name, ptr),) = literal(m, edge)
        (q,) = queries.pop((ROOT + outer, ty, name))
        eq((q.name, q.ptr, q.ty), (name, ptr, ty))
        key = PLAYER + inner, ty, name
        eq(key in queries, False)
        queries[key] = [q]
        return q

    for suffix, method, flags in (
        ("denied", "lock", (1, 0)),
        ("pending", "pending", (0, 1)),
        ("confirmed", "unlock", (0, 0)),
    ):
        outer = f"purchase_{suffix}"
        addr = m.pick("::GraphwarRootNode>::" + outer)
        seq = calls(addr, [ctrl, visible] * 2)
        for i, flag in enumerate(flags):
            get, set_visible = seq[2 * i : 2 * i + 2]
            q = move(outer, method, "Control", get)
            eq((q.site, q.name), (get.site, ("SkinBlock", "PendingBlock")[i]))
            eq(set_visible.prior[-1][2:], ("mov", "esi, 1") if flag else ("xor", "esi, esi"))
            check_unwrap(
                m,
                get,
                lines,
                method,
                f"host.set_block_visible(self, BLOCKS[{i}], {('skin', 'pending')[i]})",
            )
    direct = entries["VBoxContainer"]
    if any(n.endswith("::PlayerScreenHost>::vbox") for _, n in m.symbols):
        vbox = m.pick("::PlayerScreenHost>::vbox")
        (inner,) = calls(vbox, [direct])
    else:
        import re
        from grid_item_lookups import inline_items, reg
        from player_node_misses import calls as method_calls, location_load

        vbox = direct
        ops, first = next(method_calls(m, ready, direct))
        direct_site = ops[first][0]
        bounds = inline_items(m, ops)
        # Tie the restored loader to its stack spill. When both borrows
        # end via RAX the loader is reloaded only on the normal path.
        if bounds.drop_loader == bounds.drop_ctrl == reg("rax") and bounds.spill is not None:
            dec = next(i for i, op in enumerate(ops) if op[0] == bounds.after)
            reload = re.fullmatch(r"rax, qword ptr (\[rsp \+ 0x[0-9a-f]+\])", ops[dec - 1][3])
            eq((ops[dec - 1][2], bool(reload)), ("mov", True))
            (spill,) = [
                arg.split(", ")[1] for pc, _, op, arg in ops
                if bounds.start <= pc < bounds.after and op == "mov"
                and arg.startswith(f"qword ptr {reload[1]}, ")
            ]
            eq(reg(spill), bounds.loader)
            restore = None
        else:
            (spill,) = [
                match for pc, _, op, arg in ops
                if bounds.entry <= pc < direct_site and op == "mov"
                and (match := re.fullmatch(r"qword ptr (\[rsp \+ 0x[0-9a-f]+\]), (r\w+)", arg))
                and reg(match[2]) == bounds.loader
            ]
            restore = f"{spill[2]}, qword ptr {spill[1]}"
    (_, *boxes, _) = calls(ready, [new, vbox, vbox, vbox, refresh])
    for edge, group in zip(boxes, ("Skins", "Faces", "Hats"), strict=True):
        q = move("ready", "load_items", "VBoxContainer", edge)
        location = None
        if vbox == direct:
            eq(bounds.entry <= edge.site < bounds.after, True)
            j = next(i for i, op in enumerate(ops) if op[0] == edge.site)
            location = location_load(ops, j)
            eq(location is not None, True)
            location = location, restore
        eq((q.name, q.site), (group + "Vbox", edge.site if vbox == direct else inner.site))
        check_unwrap(
            m,
            edge,
            lines,
            "load_" + group.lower(),
            f"let vbox = host.vbox(self, {group.upper()}_VBOX)",
            location,
        )
    return queries
