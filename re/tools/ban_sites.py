"""Direct and tail edges on the connection-ID to banned-address lookup path."""
from server_table_sites import IP, INSERT, RESERVE
from value_sites import check_sites

LOOKUP = 0x44e820
CONTAINS = 0x43de50
KEY = 0x47e180
CONTAINS_NAME = (f"<hashbrown::map::HashMap<{IP}, (), std::hash::random::RandomState>>"
                 f"::contains_key::<{IP}>")
KEY_NAME = f"<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&{IP}>"
NAMES = {CONTAINS: CONTAINS_NAME, KEY: KEY_NAME}
SITES = {
    LOOKUP: {0x3e126d: 0x3dee00},
    CONTAINS: {},  # A tail jump, outside the direct-call index.
    KEY: {0x43de6c: CONTAINS, 0x43f568: INSERT[3], 0x48cc31: RESERVE[3], 0x48cdbd: RESERVE[3]},
}
TAIL = 0x44e8e3


def validate(ctx):
    check_sites(ctx, SITES, ())
    direct, rips, immediates = ctx.index()
    for pc, end in ((LOOKUP, 0x44e8e8), (CONTAINS, 0x43dfb2), (KEY, 0x47e314)):
        if ctx.fde_extent(pc) != (pc, end) or rips.get(pc):
            raise ValueError(f"{pc:#x}: unexpected ban-list span or reference")
        if sorted(immediates.get(pc, ())) != ([TAIL] if pc == CONTAINS else []):
            raise ValueError(f"{pc:#x}: expected only the tail edge to contains_key")
    if ctx.elf.read(TAIL, 5) != b"\xe9" + (CONTAINS - TAIL - 5).to_bytes(4, "little", signed=True):
        raise ValueError("is_connection_banned does not tail-call contains_key")
    if 0x3df8b4 not in direct[0x46d260] or 0x44e840 not in direct[0x47dec0]:
        raise ValueError("missing ban-list module or connection lookup")
    return NAMES


def _require(cond, msg=""):
    if not cond:
        raise AssertionError(msg)


def mac_sites(image):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from macos_closures import direct_calls
    from server_table_sites import names

    def one(prefix):
        name, = [n for n in image.names if n == prefix or n.startswith(prefix + "::<")]
        return image.one(name)

    remote = "<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>"
    ban = "graphwarrust::graphwar_ban_list::GraphwarBanList"
    module = "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>"
    handler = image.one(remote + "::handle_client_remote_event")
    lookup = image.one(f"<{ban}>::is_connection_banned")
    wk = image.one(f"{module}::get_module_wk::<{ban}>")
    add = image.one(f"{module}::add_module::<{ban}>")
    key = image.one(KEY_NAME)
    typed = dict(names())
    insert, reserve = (one(typed[a]) for a in (INSERT[3], RESERVE[3]))
    edges = [(pc, t) for pc, t in direct_calls(image, handler) if t in (wk, lookup)]
    _require([t for pc, t in edges] == [wk, lookup], edges)
    if image.arch == "x86_64":
        contains = image.one(CONTAINS_NAME)
        code = Cs(CS_ARCH_X86, CS_MODE_64)
        tail, = [pc for pc, _, insn, op in code.disasm_lite(image.span(lookup), lookup)
                 if insn == "jmp" and op == hex(contains)]
        _require(lookup <= tail < lookup + len(image.span(lookup)))
    else:
        contains = None
    for parent, count in ((contains or lookup, 1), (insert, 1), (reserve, 2)):
        _require(sum(t == key for _, t in direct_calls(image, parent)) == count)
    return handler, add, wk, lookup, contains, key


def windows_sites(vm):
    b = vm.pe.image_base

    def edge(site, expected):
        data = vm.rd(b + site, 5)
        _require(data[0] == 0xe8 and site + 5 + int.from_bytes(data[1:], "little", signed=True) == expected)
        return b + expected

    ctor = vm.method(("graphwar_ban_list", "GraphwarBanList"), "new", 0x18c680)
    _require(edge(0x170f55, 0x18c680) == ctor)
    add, wk = edge(0x170f61, 0x4e970), edge(0x198056, 0x52890)
    contains = edge(0x199c12, 0xeff30)
    for pc, label in ((add, "10add_module"), (wk, "13get_module_wk"), (contains, "12contains_key")):
        _require(any(label in n for n in vm.text[pc]))
    # R9 carries the actual queue on this build. The other four load an Rc slot.
    _require(vm.rd(b + 0x1976ca, 3) == b"\x4d\x89\xce")  # mov r14, r9
    return b + 0x197680, add, wk, None, contains, None


def android_sites(vm):
    from module_container_oracle import targets
    _, size, add, _, wk = next(row for row in targets("arm64") if row[0] == "GraphwarBanList")
    _require(size == 96)
    for site, dest in ((0x3e4364, wk), (0x3e5948, 0x408460), (0x408534, 0x3ebd24)):
        _require(int.from_bytes(vm.rd(site, 4), "little") == 0x94000000 | (((dest - site) >> 2) & 0x3ffffff))
    return 0x3e3ad0, add, wk, 0x408460, None, 0x3ebd24
