#!/usr/bin/env python3
"""Observe GraphwarNodes in the supplied Linux ELF using a small synthetic tree.

The loader, get_node_by_name wrappers, recursive functions, name comparisons,
owned_cast, ClassId initialization closures and Vec operations execute in the
ELF. Hooks provide the Godot API, the text handed back by StringName::fmt,
class membership and the out-of-engine panic endpoint. The class name is
observed when the actual initialization closure calls the class registry.

.reference/venv/bin/python re/tools/graphwar_nodes_oracle.py --check
Add --windows for the additional COFF child lookup and its GraphwarButton cast.
"""
import argparse
import collections
import re
import struct
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP, X86_REG_RCX, X86_REG_R8, X86_REG_R8D
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RSP

from addr_probe import Ctx, SO_DEFAULT
from linux_oracle import LinuxOracle, ROOT, emu, jsonl

OUT = ROOT / 'fixtures/graphwar_nodes_truth.jsonl'
BY_TYPE = 0x3af430
# Names folded into length checks, immediate comparisons and SIMD constants.
# Pass a different argument in rcx:r8 to test that the specialization ignores it.
FIXED = {
    0x3abd20: 'PlayScreen',
    0x3ad220: 'GraphwarSetupControl',
    0x3ad900: 'GraphwarFunctionInput',
    0x3adfe0: 'GraphwarPlane',
    0x3ae320: 'GraphwarAdSwitch',
    0x3ae9e0: 'LevelDescriptionEdit',
}
CHILDREN = {1: [2, 3, 6], 2: [4], 3: [5], 4: [7]}
RDI, RSI, RDX = UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX


class RootPanic(Exception):
    pass


class Oracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.ctx = Ctx(SO_DEFAULT)
        assert self.ctx.elf.data == self.data
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self.out = self.alloc(32)
        self.classes = {}
        self.hook(0x4068f0, self.check_node)
        self.hook(0x405a60, lambda _: None)
        # The synthetic SceneTree root is a Window, which inherits Node.
        self.hook(0x407dc0, lambda uc: self.wr(uc.reg_read(RDI), struct.pack(
            '<QQQ', 0, uc.reg_read(RSI), uc.reg_read(RDX))))
        self.hook(self.rq(0x9ba7d0), self.get_tree)
        self.hook(self.rq(0x9ba7d8), self.get_root)
        self.hook(self.rq(0x9ba870), self.unwrap_failed)
        self.hook(self.rq(0x9ba808), self.children)
        self.hook(self.rq(0x9ba810), self.count)
        self.hook(self.rq(0x9ba818), lambda uc: uc.reg_read(RDI))
        self.hook(self.rq(0x9ba6a8), lambda _: None)
        self.hook(0x44ccc0, self.to_node)
        self.hook(self.rq(0x9ba820), lambda uc: self.rq(uc.reg_read(RDI)))
        self.hook(self.rq(0x9ba828), self.display)
        self.hook(self.rq(0x9bc380), self.register)
        self.hook(0x409070, self.is_class)
        table = self.rq(0x9ba6b0)
        self.wr(table + 0x14f0, b'\x01')
        for off, func in ((0x3d8, self.element), (0x1228, lambda _: None), (0xc10, lambda _: None)):
            ptr = self.alloc(8)
            self.wq(table + off, ptr)
            self.hook(ptr, func)
        for start, _ in self.ctx.fde_ranges:
            if 0x3ab990 <= start <= BY_TYPE:
                self.trace(start, lambda uc, a: self.entries.append([a, uc.reg_read(RSI)]))

    def check_node(self, uc):
        op = self.rd(uc.reg_read(RSI), uc.reg_read(RDX))
        assert op in (b'upcast_ref', b'clone', b'cast'), op

    def get_tree(self, uc):
        assert self.rq(uc.reg_read(RDI)) == 6
        uc.reg_write(RDX, 1009)
        return 9

    def get_root(self, uc):
        assert self.rq(uc.reg_read(RSI)) == 9
        self.wr(uc.reg_read(RDI), struct.pack('<QQQ', int(not self.no_root), 1, 1001))

    def unwrap_failed(self, uc):
        loc = uc.reg_read(RDI)
        path = self.rd(self.rq(loc), self.rq(loc + 8))
        assert path == b'src/graphwar_nodes.rs'
        raise RootPanic(self.u32(loc + 16), self.u32(loc + 20))

    def children(self, uc):
        assert uc.reg_read(RDX) == 0
        self.wq(uc.reg_read(RDI), self.rq(uc.reg_read(RSI)))

    def count(self, uc):
        self.parent = self.rq(uc.reg_read(RDI))
        return len(CHILDREN.get(self.parent, []))

    def element(self, uc):
        child = CHILDREN[self.parent][uc.reg_read(RSI)]
        self.visits.append(child)
        return child

    def to_node(self, uc):
        child = uc.reg_read(RDI)
        uc.reg_write(RDX, child + 1000)
        return child

    def display(self, uc):
        sid = self.rq(uc.reg_read(RDI))
        text = self.names[sid].encode()
        p = self.alloc(len(text))
        self.wr(p, text)
        self.wr(self.rq(uc.reg_read(RSI)), struct.pack('<QQQ', len(text), p, len(text)))
        return 0

    def register(self, uc):
        p, length = uc.reg_read(RDI), uc.reg_read(RSI)
        name = self.rd(p, length).decode()
        self.classes[name] = (len(self.classes) + 1, p, self.rq(uc.reg_read(UC_X86_REG_RSP)))
        return self.classes[name][0]

    def is_class(self, uc):
        obj = self.rq(uc.reg_read(RDI))
        name, = [n for n, (idx, _, _) in self.classes.items() if idx == uc.reg_read(RSI)]
        if obj == 1:
            assert name in ('Node', 'Window')
            return 1
        self.casts.append([obj, name])
        return int(obj in self.compatible)

    def run(self, entry, rec, compatible, no_root=False):
        lookup = FIXED.get(rec, '目标β')
        other = lookup[:-1] + ('a' if lookup[-1].isascii() else 'α')
        # 2 matches by name but not type. 4 differs only in the final byte.
        # 7 and 3 both match; a depth-first search must see 7 first.
        self.names = {1: lookup, 2: lookup, 3: lookup, 4: other,
                      5: lookup + '!', 6: lookup, 7: lookup}
        self.no_root = no_root
        self.compatible = compatible
        self.visits, self.casts, self.entries = [], [], []
        text = ('ignored' if rec in FIXED else lookup).encode()
        p = self.alloc(len(text))
        self.wr(p, text)
        src = 6 if entry != rec else 1
        self.wr(self.out, bytes([0xaa]) * 32)
        self.invoke(entry, self.out, src, src + 1000, p, len(text))
        assert self.entries[0] == [rec, 1]
        assert all(a == rec for a, _ in self.entries)
        if rec == BY_TYPE:
            buf, count = self.rq(self.out + 8), self.rq(self.out + 16)
            assert count <= 6
            result = [self.rq(buf + 16 * i) for i in range(count)]
        else:
            assert self.rq(self.out) in (0, 1)
            result = self.rq(self.out + 8) if self.rq(self.out) else None
        return dict(visited=self.visits, cast=[a for a, _ in self.casts], found=result)

    def dis(self, start, stop=None):
        end = stop or self.ctx.fde_extent(start)[1]
        return self.md.disasm(self.ctx.read(start, end - start), start)

    def direct_calls(self, entry):
        return [x.operands[0].imm for x in self.dis(entry)
                if x.mnemonic == 'call' and x.operands[0].type == X86_OP_IMM]

    def callsites(self, entry, rec):
        direct, rip, _ = self.ctx.index()
        assert rip[0x9bac98] and self.ctx.rel[0x9bac98] == 0x3c2530
        assert entry not in self.ctx.rel.values()
        for site in direct[entry]:
            owner = self.ctx.owner(site)
            if rec in FIXED:
                yield [hex(site), hex(owner), FIXED[rec]]
                continue
            # Trace the last definitions of both argument registers, independently.
            ins = list(self.dis(owner, site))
            assert ins[-1].address + ins[-1].size == site
            ptr = length = None
            for prev in reversed(ins):
                if prev.mnemonic == 'call':
                    break
                writes = prev.regs_access()[1]
                if X86_REG_RCX in writes and ptr is None:
                    src = prev.operands[1]
                    if prev.mnemonic != 'lea' or src.type != X86_OP_MEM or src.mem.base != X86_REG_RIP:
                        break
                    ptr = prev.address + prev.size + src.mem.disp
                if (X86_REG_R8D in writes or X86_REG_R8 in writes) and length is None:
                    src = prev.operands[1]
                    if prev.mnemonic != 'mov' or src.type != X86_OP_IMM:
                        break
                    length = src.imm
                if ptr and length:
                    break
            if ptr and length:
                name = self.rd(ptr, length).decode()
                assert name.isidentifier(), name
            else:
                # Campaign levels supply a formatted name via r12 and [rsp+0x38].
                assert site == 0x4189df, hex(site)
                name = None
            yield [hex(site), hex(owner), name]

    def probe(self, rec, entry):
        cast, = [a for a in self.direct_calls(rec) if 0x447900 <= a < 0x449700]
        first = self.run(entry, rec, {1, 3, 6, 7})
        class_name, = {n for _, n in self.casts}
        _, ptr, ret = self.classes[class_name]
        row = dict(rec=hex(rec), cast=hex(cast), registry_return=hex(ret), string=hex(ptr),
                   target=class_name, fixed=FIXED.get(rec), first=first)
        row['miss'] = self.run(entry, rec, set())
        # A match in the first branch, followed by a second scenario where
        # only the final sibling succeeds, checks traversal after failed casts.
        row['last'] = self.run(entry, rec, {6})
        if entry != rec:
            row['entry'] = hex(entry)
            row['callsites'] = list(self.callsites(entry, rec))
            try:
                self.run(entry, rec, set(), no_root=True)
            except RootPanic as exc:
                row['root_panic'] = list(exc.args)
            assert row['root_panic'] == [8, 62]
        return row

    def collect(self):
        wrappers = {}
        for start, _ in self.ctx.fde_ranges:
            if 0x3aaea0 <= start < 0x3ab990:
                rec, = [a for a in self.direct_calls(start) if 0x3ab990 <= a < BY_TYPE]
                wrappers[rec] = start
        assert len(wrappers) == 11
        return [self.probe(rec, wrappers.get(rec, rec)) for rec, _ in self.ctx.fde_ranges
                if 0x3ab990 <= rec <= BY_TYPE]


def check_windows(rows):
    """Run the child entry and recursive body on the same tree as the ELF."""
    from windows_machine import WindowsMachine, DEFAULT_DLL, win_names

    vm = WindowsMachine()
    base = vm.pe.image_base
    entry = vm.method(('graphwar_nodes', 'GraphwarNodes'), 'get_child_node_by_name', 0x1d0d10)
    rec = base + 0x1cd280
    assert vm.rd(entry, 5) == struct.pack('<Bi', 0xe9, rec - entry - 5)
    assert any('13GraphwarNodes20get_node_by_name_rec17h' in n for n in vm.text[rec])
    # The actual owned_cast reads GraphwarButton's ClassId. Seed just this
    # OnceLock as initialized. A different monomorphization must not pass.
    pe = win_names.PE(DEFAULT_DLL)
    data = pe.sec('.data')
    offset, = [off for name, off, sec, *_ in pe.symbols()
               if sec == data['idx'] and name.startswith('_ZN') and 'graphwar_button..GraphwarButton$' in name
               and 'GodotClass$GT$8class_id8CLASS_ID17h' in name]
    class_id = base + data['vaddr'] + offset
    assert class_id == base + 0x14b7000
    vm.wr(class_id, struct.pack('<IH', 0, 0x4255))
    table = vm.rq(base + 0x14c5128)
    vm.wr(table + 0x14f0, b'\x01')
    lookup = '目标β'.encode()
    names = {4: '目标α'.encode(), 5: lookup + b'!'}
    p, out = vm.alloc(len(lookup)), vm.alloc(32)
    vm.wr(p, lookup)

    def children(out, node, internal, _):
        assert not internal
        vm.wq(out + 16, vm.rq(node))
        return out

    def element(array, index, *_):
        child = CHILDREN[vm.rq(array)][index]
        visited.append(child)
        return child

    def display(node, fmt, *_):
        text = names.get(vm.rq(node), lookup)
        buf = vm.alloc(len(text))
        vm.wr(buf, text)
        vm.wr(vm.rq(fmt), struct.pack('<QQQ', len(text), buf, len(text)))
        return 0

    def is_class(node, idx, *_):
        assert idx == 0x4255
        cast.append(vm.rq(node))
        return int(cast[-1] in compatible)

    def noop(*_):
        pass

    for off, callback in ((0x3d8, element), (0x1228, noop), (0xc10, noop)):
        address = vm.alloc(8)
        vm.wq(table + off, address)
        vm.hook(address, callback)
    vm.hook(base + 0x148560, noop)  # check_rtti
    vm.hook(base + 0x12d4190, noop)  # ensure_main_thread
    vm.hook(base + 0x7a0f50, children)
    vm.hook(base + 0xcc15b0, lambda a, *_: len(CHILDREN.get(vm.rq(a+16), [])))
    vm.hook(base + 0x119a640, lambda n, *_: n)
    vm.hook(base + 0x16ddd0, lambda child, *_: (child, child + 1000))
    vm.hook(base + 0x7acc20, lambda node, *_: vm.rq(node))
    vm.hook(base + 0x99f040, display)
    vm.hook(base + 0x14c890, is_class)
    vm.hook(base + 0x1e3160, noop)  # drop text allocated by display
    vm.hook(base + 0x1374b90, lambda a, b, n, _: int(vm.rd(a, n) != vm.rd(b, n)))

    row, = [r for r in rows if r['target'] == 'GraphwarButton']
    for case, compatible in [('first', {1, 3, 6, 7}), ('miss', set()), ('last', {6})]:
        visited, cast = [], []
        vm.wr(out, b'\xaa' * 32)
        vm.wq(vm.SP + 0x28, len(lookup))  # Win64 fifth argument
        assert vm.invoke(entry, out, 1, 1001, p)[0] == out
        assert vm.rq(out) in (0, 1)
        found = vm.rq(out + 8) if vm.rq(out) else None
        result = dict(visited=visited, cast=cast, found=found)
        assert result == row[case], (case, result, row[case])
    print('Windows 0x1d0d10 -> 0x1cd280 GraphwarButton: first/miss/last agree with ELF')


# name, recursive function, start (after cast), input and result stack offsets,
# success PC, panic::Location on a miss; 0x90 input means get_tree/get_root.
LOOKUPS = (
    ("GraphwarFunctionInput", 0x3ad900, 0x3a3112, 0x90, 0x358, 0x3a31ce, (1313, 98)),
    ("GraphwarPlane", 0x3adfe0, 0x3a34ac, 0x90, 0x378, 0x3a3568, (1329, 90)),
    ("PlayScreen", 0x3abd20, 0x3a3982, 0x108, 0x100, 0x3a39ad, (1342, 109)),
    ("ScreensControl", 0x3acb00, 0x3a3af7, 0x108, 0x100, 0x3a3b2f, (1352, 128)),
    ("IAP_holder", 0x3acb00, 0x3a4119, 0x108, 0x100, 0x3a4143, None),
    ("Ad_holder", 0x3acb00, 0x3a41ac, 0x108, 0x100, 0x3a41d6, None),
    ("GraphwarAdSwitch", 0x3ae320, 0x3a424f, 0x90, 0x3a8, 0x3a430b, (1375, 111)),
    ("VersionLabel", 0x3ac770, 0x3a46ca, 0x28, 0x20, 0x3a46f6, (1402, 132)),
)


class LookupResult(Exception):
    pass


class ReadyLookups(Oracle):
    """Run the startup paths from their Node receiver through the lookup branch."""

    def __init__(self):
        super().__init__()
        self.stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        for row in LOOKUPS:
            self.trace(row[5], self.reached)

    def reached(self, uc, pc):
        raise LookupResult(pc)

    def unwrap_failed(self, uc):
        loc = uc.reg_read(RDI)
        path = self.rd(self.rq(loc), self.rq(loc + 8)).decode()
        raise LookupResult(path, self.u32(loc + 16), self.u32(loc + 20))

    def execute(self, row, target, hit, no_root=False):
        name, rec, start, src, dst, stop, missing = row
        self.no_root = no_root
        self.names = {i: name for i in range(1, 8)}
        self.compatible = {7} if hit else set()
        self.visits, self.casts, self.entries = [], [], []
        self.wr(self.stack, bytes([0xaa]) * 0x600)
        obj = 6 if src == 0x90 else 1
        self.wq(self.stack + src, obj)
        self.wq(self.stack + src + 8, obj + 1000)
        try:
            self.invoke_sparse(start, stack=self.stack)
        except LookupResult as exc:
            result = exc.args
        else:
            raise AssertionError(name)
        if no_root:
            assert result == ('src/graphwar_nodes.rs', 8, 62) and not self.entries, (name, result)
            return
        assert self.entries[0] == [rec, 1] and all(a == rec for a, _ in self.entries)
        assert {cls for _, cls in self.casts} == {target}
        assert self.rq(self.stack + dst) == int(hit)
        if hit:
            assert self.rq(self.stack + dst + 8) == 7 and self.visits == [2, 4, 7]
        else:
            assert self.visits == [2, 4, 7, 3, 5, 6]
        if hit or not missing:
            assert result == (stop,), (name, result)
        else:
            assert result == ('src/graphwar_root_node.rs', *missing), (name, result)

    def verify(self, rows):
        targets = {int(r['rec'], 16): r['target'] for r in rows}
        global_searches = set()
        for row in LOOKUPS:
            target = targets[row[1]]
            self.execute(row, target, True)
            self.execute(row, target, False)
            if row[3] == 0x90:
                self.execute(row, target, True, no_root=True)
                global_searches.add(target)
        assert global_searches == {'GraphwarPlane', 'GraphwarAdSwitch', 'GraphwarFunctionInput'}
        print('Root startup: 8 hits, 6 required and 2 optional misses, 3 missing windows')
        return global_searches


def check_library(path, rows, windows, inlined):
    # Debug symbols provide an independent guard against a class only being
    # mentioned in a table or a generic method with no instantiated caller.
    symbols = subprocess.check_output(['nm', '-C', '--defined-only', path], text=True)
    live = collections.Counter(re.findall(
        r'gw2_rebuild::graphwar_nodes::GraphwarNodes>?::(get_node_by_\w+)::<[^<>\n]*::(\w+)>',
        symbols))
    expected = collections.Counter()
    for row in rows:
        if 'entry' in row:
            expected['get_node_by_name', row['target']] += 1
        method = 'get_node_by_type_rec' if int(row['rec'], 16) == BY_TYPE else 'get_node_by_name_rec'
        expected[method, row['target']] += 1
    # The three global searches in ready share graphwar_nodes.rs:8:62 with
    # the 11 standalone wrappers. Count these separately from Linux entries.
    assert all(('get_node_by_name', target) not in expected for target in inlined)
    expected.update(('get_node_by_name', target) for target in inlined)
    if windows:
        live.update(re.findall(
            r'gw2_rebuild::graphwar_nodes::GraphwarNodes>?::(get_child_node_by_name)::<[^<>\n]*::(\w+)>',
            symbols))
        expected['get_child_node_by_name', 'GraphwarButton'] += 1
    if live != expected:
        raise SystemExit(f'GraphwarNodes debug symbols differ: missing={expected - live}, extra={live - expected}')
    print(f'{path}: {sum(live.values()) - len(inlined)} standalone + '
          f'{len(inlined)} inlined method/type pairs present')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--library', help='compare a local debug gdext build via nm -C')
    parser.add_argument('--windows', action='store_true', help='also execute the PE child entry')
    args = parser.parse_args()
    rows = Oracle().collect()
    assert len(rows) == 18 and sum(len(r.get('callsites', [])) for r in rows) == 80
    inlined = ReadyLookups().verify(rows)
    if args.windows:
        check_windows(rows)
    jsonl(OUT, rows, args.write)
    if args.library:
        check_library(args.library, rows, args.windows, inlined)


if __name__ == '__main__':
    main()
