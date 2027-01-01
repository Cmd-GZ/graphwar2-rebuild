"""Static GraphwarNodes branches. The default scope is the four F1 types.

Only immediate calls / tail jumps and Linux RIP-relative relocated slots.
Outer helper paths are call-graph observations, not executions of callbacks.
"""

from bisect import bisect_right
from collections import Counter, defaultdict
import json
import re
import struct
from typing import NamedTuple

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from graphwar_nodes_oracle import OUT
from linux_oracle import REF_DIR, ROOT
from player_grid_methods import matches
from replay_owner import eq

COUNTS = dict(VBoxContainer=7, GraphwarSetupControl=3, Control=17, GraphwarRootNode=24)
N1_COUNTS = dict(
    RichTextLabel=2,
    LineEdit=5,
    Label=4,
    GraphwarLanVBox=1,
    GraphwarButton=9,
    HBoxContainer=1,
    Button=7,
)
X86 = Cs(CS_ARCH_X86, CS_MODE_64)
ARM = Cs(CS_ARCH_ARM64, CS_MODE_ARM)


class Edge(NamedTuple):
    owner: int
    site: int
    target: int
    op: str
    prior: list


class Query(NamedTuple):
    site: int
    tail: bool
    ty: str
    name: str
    ptr: int


def typed(symbols, method, counts=COUNTS):
    rows = [
        (pc, n.rsplit("::", 1)[1][:-1])
        for pc, n in symbols
        if f"::GraphwarNodes>::{method}::<" in n and n.endswith(">")
    ]
    found = [(a, t) for a, t in rows if t in counts]
    eq(Counter(t for _, t in found), Counter(counts.keys()))
    eq(len(dict(found)), len(counts))
    return dict(found)


def edges(buf, base, starts, targets, rel=None, arm=False):
    """Filter by destination first, then decode from the function start."""
    pattern = rb"[\x94-\x97\x14-\x17]" if arm else rb"[\xe8\xe9]|\xff[\x15\x25]"
    cache = {}
    for match in re.finditer(pattern, buf):
        k = match.start()
        if arm:
            if k % 4 != 3:
                continue
            k -= 3
            field = struct.unpack_from("<I", buf, k)[0] & 0x3FFFFFF
            dest = base + k + 4 * ((field ^ 0x2000000) - 0x2000000)
        else:
            if match.end() + 4 > len(buf):
                continue
            dest = base + match.end() + 4 + struct.unpack_from("<i", buf, match.end())[0]
            if len(match[0]) == 2:
                dest = rel.get(dest) if rel else None
        if dest not in targets:
            continue
        pc = base + k
        i = bisect_right(starts, pc) - 1
        owner = starts[i]
        if owner not in cache:
            data = buf[owner - base : starts[i + 1] - base]
            cache[owner] = list((ARM if arm else X86).disasm_lite(data, owner))
        ops = cache[owner]
        j = next(j for j, ins in enumerate(ops) if ins[0] == pc)
        _, size, op, arg = ops[j]
        assert op in ("call", "jmp", "b", "bl"), hex(pc)
        if size == 6:
            assert arg.startswith("qword ptr [rip ")
        else:
            eq(int(arg.lstrip("#"), 0), dest)
        yield Edge(owner, pc, dest, op, ops[max(j - 40, 0) : j])


def literal(m, e, ptr="rcx", length="r8d", team=False):
    """Read the caller's literal and length. The team loop merges two RBX definitions."""
    back = e.prior[::-1]

    def definition(reg):
        for ins in back[:10]:
            assert ins[2] != "call", (hex(e.site), reg)
            if ins[3].startswith(reg + ", "):
                return ins
        raise ValueError((hex(e.site), "missing definition", reg))

    _, _, op, arg = definition(length)
    eq(op, "mov")
    n = int(arg.split(", ")[1], 0)
    assert 0 < n <= 64, hex(e.site)
    if team:
        eq(back[0][2:], ("mov", "rcx, rbx"))
        ptr = "rbx"
    loads = [
        pc + size + struct.unpack("<i", m.rd(pc + size - 4, 4))[0]
        for pc, size, op, arg in (back if team else [definition(ptr)])
        if op == "lea" and arg.startswith(ptr + ", [rip ")
    ]
    eq(len(loads), 2 if team else 1)
    for p in loads:
        name = m.rd(p, n).decode()
        assert name.isidentifier(), (hex(e.site), name)
        yield name, p


def linux(m):
    from v2_task_d12_calls import LinuxElf

    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    rows = [r for r in map(json.loads, OUT.read_text().splitlines()) if r["target"] in COUNTS]
    entries = {int(r["entry"], 16): r["target"] for r in rows}
    rec = {int(r["rec"], 16): r["target"] for r in rows}
    names = {
        int(a, 16): n.replace(".rs::", "::")
        for line in (ROOT / "fixtures/global_triage.tsv").read_text().splitlines()
        if line.startswith("0x")
        for a, n in [line.split("\t", 2)[:2]]
    }
    sec = elf.secs[".text"]
    base = sec["addr"]
    eq(m.relative_slots[0x9BAC98], 0x3C2530)
    queries, control, observed = defaultdict(list), [], set()
    for e in edges(
        m.rd(base, sec["size"]), base, elf.fde_lo, entries.keys() | {0x3C2530}, m.relative_slots
    ):
        eq(elf.fde_of(e.site)[0], e.owner)
        if e.target == 0x3C2530:
            if (
                m.rd(e.site, 2) == b"\xff\x15"
                and e.site + 6 + struct.unpack("<i", m.rd(e.site + 2, 4))[0] == 0x9BAC98
            ):
                control.append(e.site)
            continue
        eq(e.op, "call")
        ty = entries[e.target]
        ((name, ptr),) = [(ty, 0)] if ty == "GraphwarSetupControl" else literal(m, e)
        observed.add((hex(e.site), hex(e.owner), name, ty))
        queries[names[e.owner], ty, name].append(Query(e.site, False, ty, name, ptr))
    eq(control, [0x3C30C1, 0x3E2D35])
    eq(observed, {(s, o, n, r["target"]) for r in rows for s, o, n in r["callsites"]})
    eq(Counter(t for _, _, _, t in observed), COUNTS)
    eq((len({o for _, o, _, _ in observed}), len({q for _, _, q, _ in observed})), (31, 15))
    print("Linux original 51 direct branches, 31 callers, 15 names", COUNTS)
    return entries, rec, queries


SCREEN = "gw2_rebuild::graphwar_player_screen_control"
FILE_HOST = "gw2_rebuild::graphwar_player_config::godot_host::GodotPlayerConfigFile"
SCREEN_HOST = SCREEN + "::live::GodotPlayerScreenHost"
CONTROL = f"<{SCREEN}::GraphwarPlayerScreenControl>"
SKIN_REFRESH = f"<{FILE_HOST} as {SCREEN}::SkinSelection>::refresh"
SCREEN_REFRESH = f"<{SCREEN_HOST} as {SCREEN}::SkinSelection>::refresh"


def skin_route(symbols):
    """Identify both entries for the same click when the thunk is inlined."""
    method = CONTROL + "::skin_button_pressed"
    helpers = [(pc, n) for pc, n in symbols if n.endswith("::SkinSelection>::refresh")]
    if not helpers:
        eq(any(n == method for _, n in symbols), False)
        return (), None, None
    (refresh, name), = helpers
    buttons = [(pc, n) for pc, n in symbols if n == method or n.startswith(method + "::<")]
    if name == SKIN_REFRESH:
        # Earlier file hosts can inline the button into the click thunk.
        (entry,) = [pc for pc, n in symbols if "::PlayerScreenHost>::SKIN_PRESSED::" in n
                    and n.endswith(">::call_once")]
        if not buttons:
            return (entry,), None, refresh
        (button, spec), = buttons
        eq(spec, f"{method}::<{FILE_HOST}>")
        return (entry,), button, refresh

    eq(name, SCREEN_REFRESH)
    (button, spec), = buttons
    eq(spec, method)
    outer = CONTROL + "::load_skins"
    (a, closure), = [(pc, n) for pc, n in symbols if matches(n, "load_skins", closure=True)]
    # The closure type in FnOnce omits the method's turbofish separator.
    shims = {
        f"<{outer}{args}::{{closure#0}} as core::ops::function::FnOnce<(&str,)>>"
        "::call_once::{shim:vtable#0}": bool(args)
        for args in ("", f"<{SCREEN_HOST}>")
    }
    (b, typed), = [(pc, shims[n]) for pc, n in symbols if n in shims]
    eq(typed, closure.startswith(outer + "::<"))
    eq(a != b, True)
    return (a, b), button, refresh


def owner_name(name):
    if name == SKIN_REFRESH:
        return "graphwar_player_config::GodotPlayerConfigFile::refresh"
    if "::PlayerScreenHost>::SKIN_PRESSED::" in name:
        return "graphwar_player_screen_control::GraphwarPlayerScreenControl::skin_button_pressed"
    match = re.fullmatch(
        r"<gw2_rebuild::(\w+)::(?:live::)?(\w+)(?: as .*?)?>::(\w+)(?:::<.*>)?", name
    )
    assert match, name
    return "::".join(match.groups())


MEDIA_HELPERS = {
    "<gw2_rebuild::graphwar_root_node::GraphwarRootNode>::publish_media::"
    f"<gw2_rebuild::graphwar_root_node::{owner}>"
    for owner in ("GraphwarRootNode", "RootCaptureProxy")
}


VIDEO_FRAME = (
    "<gw2_rebuild::graphwar_root_node::GraphwarRootNode>::capture_video_frame::"
    "<gw2_rebuild::graphwar_root_node::GraphwarRootNode>"
)


ROOT_TYPE = "gw2_rebuild::graphwar_root_node::GraphwarRootNode"
FINISH_VIDEO = (
    f"<{ROOT_TYPE}>::finish_video::<{ROOT_TYPE}, "
    f"<{ROOT_TYPE}>::capture_video_frame<{ROOT_TYPE}>::{{closure#0}}>"
)


def inlined_media(m, publications, finishes):
    """Bind the three in-process publication sites to image, summary and clip."""
    image, summary, clip = publications
    eq(len({e.owner for e in publications}), 1)
    (logger,) = [a for a, n in m.symbols if n.endswith("::MediaPathHost>::media_log")]
    for edge, line in zip(publications, (939, 1022, 1096), strict=True):
        eq(edge.op, "call")
        log = max(i for i, ins in enumerate(edge.prior) if ins[2] == "call")
        eq(edge.prior[log - 1][2:], ("mov", f"esi, {line:#x}"))
        pc, size, _, arg = edge.prior[log]
        eq(arg.startswith("qword ptr [rip "), True)
        disp = struct.unpack("<i", m.rd(pc + size - 4, 4))[0]
        eq(m.relative_slots[pc + size + disp], logger)
        pc, size, op, arg = edge.prior[-2]
        eq((op, arg.startswith("rsi, [rip ")), ("lea", True))
        disp = struct.unpack("<i", m.rd(pc + size - 4, 4))[0]
        method = b"publish_image_to_album" if edge == image else b"publish_video_to_album"
        eq(m.rd(pc + size + disp, len(method)), method)
        eq(edge.prior[-1][2:], ("mov", "rdi, r15" if edge == image else "rdi, r13"))
    # The next call on each video path finishes that same recording.
    eq(len(finishes), 2)
    flags = (("mov", "esi, 1"), ("xor", "esi, esi"))
    for edge, finish, flag in zip((summary, clip), finishes, flags, strict=True):
        eq((finish.owner, finish.op), (edge.owner, "call"))
        eq(finish.prior[-2][2:], edge.prior[-1][2:])
        eq(finish.prior[-1][2:], flag)
        last = next(i for i in reversed(finish.prior) if i[2].startswith(("call", "j", "ret")))
        eq(last[0], edge.site)
    print("inlined image, summary and clip publication", [hex(e.site) for e in publications])


def setup_name(m, entries, rec):
    """Optimized players can specialize all three setup calls to a fixed name."""
    (wrapper,) = [p for p, ty in entries.items() if ty == "GraphwarSetupControl"]
    (body,) = [p for p, ty in rec.items() if ty == "GraphwarSetupControl"]
    end = min(pc for pc, _ in m.symbols if pc > body)
    ops = list(X86.disasm_lite(m.rd(body, end - body), body))
    match = [i for i, (_, _, op, _) in enumerate(ops) if op == "pcmpeqb"]
    if not match:
        return None
    # Require the wrapper to call this specialization, and the full 16+4
    # comparison, including the padding in the second PCMPEQB operand.
    stop = min(pc for pc, _ in m.symbols if pc > wrapper)
    (forward,) = edges(m.rd(wrapper, stop - wrapper), wrapper, [wrapper, stop], {body}, m.relative_slots)
    eq(forward.op, "call")
    i, j = match
    eq(j, i + 2)
    seq = [(op, arg) for _, _, op, arg in ops]
    # The optimized String can move by a stack slot. Match capacity,
    # pointer and length together before accepting the shifted comparison.
    if seq[i - 4] == ("mov", "rdi, qword ptr [rsp + 0x20]"):
        eq(seq[i - 5], ("mov", "rsi, qword ptr [rsp + 0x18]"))
        eq(seq[i - 3], ("cmp", "qword ptr [rsp + 0x28], 0x14"))
    else:
        eq(seq[i - 3], ("cmp", "qword ptr [rsp + 0x20], 0x14"))
    eq(seq[i - 2][0], "jne")
    eq(seq[i - 1], ("movdqu", "xmm0, xmmword ptr [rdi]"))
    eq(seq[i + 1], ("movd", "xmm1, dword ptr [rdi + 0x10]"))
    eq(seq[j + 1 : j + 4], [
        ("pand", "xmm1, xmm0"), ("pmovmskb", "eax, xmm1"), ("cmp", "eax, 0xffff")
    ])
    eq(seq[j + 4][0], "je")
    eq(int(seq[i - 2][1], 0), ops[j + 5][0])

    def constant(k, xmm):
        pc, size, _, arg = ops[k]
        eq(arg.startswith(xmm + ", xmmword ptr [rip "), True)
        disp = struct.unpack("<i", m.rd(pc + size - 4, 4))[0]
        return m.rd(pc + size + disp, 16)

    fixed = constant(i, "xmm0") + constant(j, "xmm1")
    eq(fixed, b"GraphwarSetupControl" + bytes(12))
    print("setup name folded in recursive query", hex(body), hex(ops[i][0]), hex(ops[j][0]))
    return fixed[:20].decode()


def player(m, path):
    from loc_xrefs import Elf

    entries = typed(m.symbols, "get_node_by_name")
    rec = typed(m.symbols, "get_node_by_name_rec")
    names = dict(m.symbols)
    helpers = {
        "live_backend",
        "scene_root",
        "root_node",
        "live_root",
        "call_album_holder",
        "vbox",
        "root_loader",
        "on_setup_clear_state",
        "on_enable_play_chat_button",
    }
    aux = {
        a for a, n in m.symbols if n.startswith("<gw2_rebuild::") and n.split(">::")[-1] in helpers
    }
    click, button, refresh = skin_route(m.symbols)
    if refresh:
        aux.add(refresh)
    # Validate both physical callbacks but count the shared button lookup once.
    buttons = {button} if button else set()
    # With video support, image and video saves share one holder lookup.
    media = [a for a, n in m.symbols if n in MEDIA_HELPERS]
    if media:
        eq(len(media), 1)
        aux.update(media)
    frames = [a for a, n in m.symbols if n == VIDEO_FRAME]
    if frames:
        eq((len(media), len(frames)), (1, 1))
        aux.update(frames)
    finishes = [a for a, n in m.symbols if n == FINISH_VIDEO and not frames]
    if finishes:
        eq((len(media), len(finishes)), (1, 1))
    sec = Elf(path).sec(".text")
    base = sec["addr"]
    incoming, direct = defaultdict(list), []
    for e in edges(
        m.rd(base, sec["size"]), base, sorted(names),
        entries.keys() | aux | buttons | set(finishes), m.relative_slots
    ):
        if e.target in entries:
            direct.append(e)
        else:
            incoming[e.target].append(e)

    if refresh:
        if button:
            (edge,) = incoming[refresh]
            eq((edge.owner, edge.op), (button, "call"))
        callers = incoming[button or refresh]
        eq(sorted((e.owner, e.op) for e in callers), sorted((pc, "call") for pc in click))
        if names[refresh] == SCREEN_REFRESH:
            for e in callers:
                eq(e.prior[-4][2:], ("cmp", "qword ptr [rbx + 0x10], 0"))
                eq(e.prior[-3][2], "jne")
                eq(e.prior[-2][2:], ("mov", "qword ptr [rbx + 0x10], 0xffffffffffffffff"))
                eq(e.prior[-1][2:], ("lea", "rdi, [rbx + 0x18]"))
            # Release the config borrow before passing the controller to refresh.
            (edge,) = incoming[refresh]
            eq(
                [op[2:] for op in edge.prior[-5:]],
                [("inc", "qword ptr [r12 + 0x10]"), ("lea", "rdi, [rsp + 8]"),
                 ("mov", "rsi, r15"), ("mov", "rdx, r14"), ("mov", "rcx, rbx")],
            )
        print("skin click", [hex(e.site) for e in callers], "refresh", hex(refresh))
        eq([entries[e.target] for e in direct if e.owner == refresh], ["GraphwarRootNode"])
    if media:
        root = "graphwar_root_node::GraphwarRootNode::"
        process = root + "process"
        if frames:
            eq([owner_name(names[e.owner]) for e in incoming[frames[0]]], [process] * 2)
        publications = incoming[media[0]]
        if finishes:
            eq([owner_name(names[e.owner]) for e in publications], [process] * 3)
            inlined_media(m, publications, incoming[finishes[0]])
        else:
            eq(
                Counter(owner_name(names[e.owner]) for e in publications),
                Counter([process, root + "capture_video_frame" if frames else process]),
            )

    def roots(e, chain=()):
        if e.owner in aux:
            assert e.owner not in chain and incoming[e.owner], names[e.owner]
            for outer in incoming[e.owner]:
                for owner, _ in roots(outer, chain + (e.owner,)):
                    yield owner, outer
        else:
            yield owner_name(names[e.owner]), e

    # Follow the holder name through shared capture and publication helpers.
    # Its recursive lookup is checked separately from the window wrappers.
    m.holder_names = []
    for pc, symbol in m.symbols:
        if not symbol.endswith("::MediaCaptureHost>::call_album_holder"):
            continue
        for site in incoming[pc]:
            if finishes:
                eq(site.owner, media[0])
                eq(site.prior[-4][2:], ("mov", "r8d, 0x16"))
            for owner, _ in roots(site):
                eq(owner, "graphwar_root_node::GraphwarRootNode::process")
                m.holder_names.extend(literal(m, site, "rsi", "edx"))
    if m.holder_names or finishes:
        count = 1 + bool(media) + bool(frames or finishes)
        eq(Counter(name for name, _ in m.holder_names),
           Counter(IOS_album_holder=count, Android_mediastore_holder=count))

    queries = defaultdict(list)
    folded_setup = setup_name(m, entries, rec)
    for e in direct:
        ty = entries[e.target]
        method = owner_name(names[e.owner]).split("::")[-1]
        for owner, outer in roots(e):
            if ty == "GraphwarSetupControl" and folded_setup:
                values = [(folded_setup, 0)]
            elif method in ("root_loader", "call_album_holder"):
                values = literal(m, outer, "rsi", "edx")
            elif method == "vbox":
                # The controller is now passed before the name. Earlier hosts owned the Node.
                (args,) = (
                    pair for obj, pair in (("[rdx + 0x10]", ("rcx", "r8d")), ("[rsi + 0x18]", ("rdx", "ecx")))
                    if any(op == "mov" and arg.endswith("ptr " + obj) for _, _, op, arg in e.prior)
                )
                values = literal(m, outer, *args)
            else:
                loop = method == "process" and ty == "VBoxContainer"
                values = literal(m, e, team=loop)
            for name, ptr in values:
                queries[owner, ty, name].append(Query(e.site, e.op == "jmp", ty, name, ptr))
    print(
        "Player wrapper branches",
        dict(Counter(e.op for e in direct)),
        "expanded paths",
        sum(map(len, queries.values())),
    )
    print("Player query groups by method (direct branches, before helper expansion)")
    for ty in COUNTS:
        counts = Counter(
            owner_name(names[e.owner]).split("::", 1)[1] for e in direct if entries[e.target] == ty
        )
        print(ty, dict(counts))
    return entries, rec, queries


def android_calls(counts, roots=None):
    """Resolve the hash-only Android wrappers through the actual CLASS_ID loads."""
    from hashlib import sha256
    from module_container_oracle import ANDROID
    from naming_android import Elf64, android_names, android_universe, demangle_all

    so = Elf64(REF_DIR / "steam/android-2.0.60/libgraphwarrust.so")
    eq(sha256(so.data).hexdigest(), ANDROID)
    sizes = android_universe(so)
    symbols = android_names(so, sizes)
    ids = [s for s in so.symtab() if "CLASS_ID" in s["name"]]
    classes = {}
    for item, n in zip(ids, demangle_all([s["name"] for s in ids])):
        ty = n.split(" as ")[0].split("::")[-1]
        if " as godot_core::obj::traits::GodotClass>::class_id::CLASS_ID" in n and ty in counts:
            classes[item["value"]] = ty
    eq(Counter(classes.values()), Counter(counts.keys()))

    def ops(pc):
        return list(ARM.disasm_lite(so.read(pc, sizes[pc]), pc))

    def calls(pc, label):
        targets = (int(arg[1:], 0) for _, _, op, arg in ops(pc) if op == "bl")
        return [
            dst for dst in targets if any(label in s["demangled"] for s in symbols.get(dst, ()))
        ]

    entries = {}
    if roots is None:
        roots = sorted(
            pc for pc, rows in symbols.items()
            if any((n["module"], n["method"]) == ("graphwar_nodes", "get_node_by_name")
                   for n in rows)
        )
    eq(len(roots), len(counts))
    for pc in roots:
        eq(
            (symbols[pc][0]["module"], symbols[pc][0]["method"]),
            ("graphwar_nodes", "get_node_by_name"),
        )
        (rec,) = calls(pc, "::GraphwarNodes::get_node_by_name_rec::")
        (cast,) = calls(rec, "::owned_cast::")
        (reader,) = calls(cast, "GodotClass>::class_id::") or [cast]
        body = ops(reader)
        slots = []
        for j, ins in enumerate(body):
            if ins[2:] != ("ldar", "w8, [x8]"):
                continue
            page, add = body[j - 2 : j]
            if add[2] == "adr" and add[3].startswith("x8, #"):
                slot = int(add[3].split("#")[1], 0)
            else:
                eq((page[2], add[2]), ("adrp", "add"))
                assert page[3].startswith("x8, #") and add[3].startswith("x8, x8, #")
                slot = sum(int(op[3].split("#")[1], 0) for op in (page, add))
            if slot in classes:
                slots.append(slot)
        (slot,) = slots
        entries[pc] = classes[slot]
        print(
            "Android",
            entries[pc],
            hex(pc),
            "->",
            hex(rec),
            "->",
            hex(cast),
            "class_id",
            "inline" if reader == cast else hex(reader),
            "CLASS_ID",
            hex(slot),
        )
    eq(Counter(entries.values()), Counter(counts.keys()))
    text = so.sec(".text")
    sites = []
    for e in edges(
        so.read(text["addr"], text["size"]), text["addr"], sorted(sizes), entries, arm=True
    ):
        assert e.site < e.owner + sizes[e.owner]
        sites.append((e, symbols[e.owner]))
    return entries, sites


def android():
    entries, calls = android_calls(COUNTS, (0x3A2014, 0x3A21DC, 0x3A22C0, 0x3A238C))
    seen = Counter()
    for e, names in calls:
        (n,) = [s for s in names if s["game"]]
        seen["::".join(n[k] for k in ("module", "type", "method")), entries[e.target]] += 1
    return seen


def cross(queries):
    from macos_history import method_key
    from macos_symbols import images

    expected = Counter((owner, ty) for (owner, ty, _), rows in queries.items() for _ in rows)
    eq(android(), expected)
    for arch, image in images().items():
        symbols = [(pc, name) for name, addresses in image.names.items() for pc in addresses]
        entries = typed(symbols, "get_node_by_name")
        rec = typed(symbols, "get_node_by_name_rec")
        names = {pc: method_key(n) for pc, n in symbols}
        seen, linked = Counter(), Counter()
        for e in edges(
            image.data[: image.starts[-1]],
            0,
            image.starts,
            entries.keys() | rec.keys(),
            arm=arch == "arm64",
        ):
            if e.owner in entries:
                eq(rec[e.target], entries[e.owner])
                linked[entries[e.owner]] += 1
                print("Mac", arch, entries[e.owner], hex(e.owner), "->", hex(e.target))
            if e.target in entries:
                seen[names[e.owner], entries[e.target]] += 1
        eq(linked, Counter(COUNTS.keys()))
        eq(seen, expected)
    print("Android arm64 and Mac x86_64/arm64: 51 direct typed caller edges each")
