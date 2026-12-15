#!/usr/bin/env python3
"""Resolve the reusable and consuming slots of the original button callbacks.

Observe the installed tables in Linux. Locate the corresponding references
inside Android parents by closure symbol and panic line, and in Mach-O by
the names of *both* slots. Earlier Apple releases are optional controls.
"""
import argparse
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM

from addr_probe import Ctx, SO_DEFAULT, maybe_location
from function_button_oracle import Buttons
from itch_reference import ROOT, require
from macos_grid_check import references
from macos_history import TARGET, load, tsv
from macos_symbols import images
from module_container_oracle import AndroidOracle
from setup_request_oracle import Requests

OUT = ROOT / 'fixtures/button_callbacks.tsv'
NODE = 'graphwar_root_node', 'GraphwarRootNode', 'ready'
GENERAL = 'button_manager', 'ButtonManager', 'new'
REPLAY = 'graphwar_replay_control', 'GraphwarReplayScreenControl', 'update_replay_list'
KEYPAD = 'function_button_manager', 'FunctionButtonManager', 'new'
SETUP = 'graphwar_setup_control', 'GraphwarSetupControl', 'ready'
ENTRY = 'graphwar_setup_control', 'GraphwarSetupControl', 'connect_entry_buttons'

# Source order. The labels identify consumers, not inferred Rust fn names.
PARENTS = {
    NODE: (0x3a2e10, (1319, 1324, 1338, 1348),
           ('input_update', 'input_submit', 'command_sender', 'keypad_fire')),
    GENERAL: (None, (29,), ('all_buttons',)),
    KEYPAD: (0x3f0270, (33,), ('play_buttons',)),
    SETUP: (0x4cf670, (669, 678, 687, 696, 705, 728, 772, 793),
            ('AxisModeButton', 'FunctionModeButton', 'TurnModeButton', 'TurnTimeButton',
             'LockButton', 'ChatButtonSetup+ChatButtonPlay', 'game_state_info_event', 'chat_message_event')),
    ENTRY: (0x4c4c20, (263, 270, 277, 284),
            ('ChangeTeamButton', 'RemovePlayerButton', 'AddSoldierButton', 'RemoveSoldierButton')),
}


def installed():
    b = Buttons(set(range(1, 8)))
    b.setup_row()
    rows = [b.rq(b.editor + 0x60), b.rq(b.editor + 0x70), b.rq(b.general + 56), b.rq(b.keypad + 56)]
    for manager in (b.general, b.keypad):
        slots = set()
        for node in b.buttons(manager):
            for i, (owner, _, _) in enumerate(b.subscribers(node)):
                if owner == manager:
                    slots.add(b.rq(b.rq(b.button[node] + 64) + 16 * i + 8))
        vt, = slots
        rows.append(vt)

    q = Requests(23, [])
    by_name = {name: q.rq(q.rq(p + 64) + 8) for p, name in q.nodes.items() if q.rq(p + 72)}
    by_name.update({name: vt for _, name, _, vt in q.entries()})
    for parent in (SETUP, ENTRY):
        for label in PARENTS[parent][2]:
            vt, = {by_name[name] for name in label.split('+')}
            rows.append(vt)
    require(len(set(rows)) == len(rows) == 18, 'unexpected table reuse')
    return b, iter(rows)


def refs(arm, addr, raw):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    return tuple(dict.fromkeys(references(md.disasm(raw, addr), arm)))


def slots(read, vt):
    size, align, once, body = struct.unpack('<4Q', read(vt + 8, 32))
    require(size and align == 8 and body != once, f'bad callback table at {vt:#x}')
    return size, once, body


def elf_tables():
    elf, live = installed()
    ctx = Ctx(SO_DEFAULT)
    android = AndroidOracle()
    symbols = list(tsv('denom_outside.tsv'))
    for key, (addr, lines, labels) in PARENTS.items():
        module, owner, method = key
        # On both ELFs the constructor for the general manager was inlined.
        parent = key if addr else NODE
        pc = PARENTS[parent][0]
        start, end = ctx.fde_extent(pc)
        require(start == pc, f'wrong FDE at {pc:#x}')
        local = refs(False, pc, elf.rd(pc, end - pc))

        def matches(k, form):
            return [r for r in symbols if (r['module'], r['owner'], r['method']) == k and r['form'] == form]

        outer, = matches(parent, 'business')
        arm = int(outer['android_addr'], 16)
        peer = refs(True, arm, android.rd(arm, int(outer['st_size'])))
        children = matches(key, 'closure')
        require(len(children) == len(lines), f'unexpected Android closure count for {key}')
        for n, (line, label) in enumerate(zip(lines, labels, strict=True)):
            vt = next(live)
            require(vt in local, f'installed {vt:#x} not referenced by {pc:#x}')
            size, once, body = slots(elf.rd, vt)
            require(all(ctx.fde_extent(p)[0] == p for p in (once, body)), f'not an entry at {label}')
            if key in (ENTRY, SETUP) and n < 4:
                # Both slots carry a Location for the inlined client request
                # and one for its enclosing setup closure (16 shared F1 rows).
                request_line = (190 if key == ENTRY else 206) + 4 * n
                expected = {f'src/graphwar_setup_control.rs:{line}:{72 if key == ENTRY else 76}',
                            f'src/graphwar_game_client.rs:{request_line}:26'}
                for slot in (once, body):
                    _, hi = ctx.fde_extent(slot)
                    locations = {loc for ptr in refs(False, slot, elf.rd(slot, hi - slot))
                                 if (loc := maybe_location(ctx, ptr)) and loc.startswith('src/')}
                    require(locations == expected, f'{label} {slot:#x} Location mismatch: {locations}')
            member, = [r for r in children if f'{module}.rs:{line}' in r['game_loc'].split(',')]
            entry = int(member['android_addr'], 16)
            # The consumer and its two slots must belong to the same table.
            arm_vt, = [v for v in peer if 0x800000 <= v < 0x900000 and v % 8 == 0
                       and android.rq(v + 32) == entry]
            arm_size, arm_once, arm_body = slots(android.rd, arm_vt)
            require(arm_size == size and arm_body == entry, f'Android capture differs at {label}')
            yield key, n, label, size, (pc, vt, once, body), (arm, arm_vt, arm_once, arm_body)
    require(next(live, None) is None, 'unmatched installation')


def method_name(key):
    module, owner, method = key
    name = f'graphwarrust::{module}::{owner}'
    if method == 'ready':
        kind = 'Node' if key == NODE else 'Control'
        name += f' as godot_core::gen::classes::{kind.lower()}::re_export::I{kind}'
    return f'<{name}>::{method}'


def mac_tables(m, rows, *, events=False, callers=None):
    def read(a, size):
        return m.data[a:a + size]

    locations = {}
    for key in dict.fromkeys(r[0] for r in rows):
        outer = method_name(key)
        if key == REPLAY:
            # update_replay_list is inlined into process in the supplied images.
            outer = method_name((*key[:2], 'process'))
        if key[2] == 'subscribe_to_events' and outer not in m.names:
            outer = method_name((*key[:2], 'new'))
        if key == GENERAL and outer not in m.names:
            outer = method_name(NODE)
        if callers is not None:
            outer = method_name(callers[key])
        pc = m.one(outer)
        locations[key] = (pc, refs(m.arch == 'arm64', pc, m.span(pc)))
    used = set()
    result = []
    for key, n, label, size, *_ in rows:
        pc, local = locations[key]
        body_name = method_name(key) + '::{closure#%d}' % n
        # The binary folds the six dirty flags and two obstacle add/destroy handlers.
        dirty = events and key[:2] == ('entity_drawer', 'EntityDrawer')
        if events and (dirty or label == 'destroy_obstacle_event') and body_name not in m.names:
            body_name = method_name(key) + '::{closure#0}'
        event = events or (key == SETUP and n >= 6)
        arg = 'graphwarrust::graphwar_event::GraphwarEvent' if event else 'str'
        shim = f'<{body_name} as core::ops::function::FnOnce<(&{arg},)>>::call_once::{{shim:vtable#0}}'
        once, body = m.one(shim), m.one(body_name)
        candidates = [v for v in local if 0 < v <= len(m.data) - 40 and v % 8 == 0
                      and struct.unpack_from('<Q', m.data, v + 32)[0] == body and v not in used]
        count = 6 - n if dirty else (2 if events and key[1] == 'GraphwarPlane' and label == 'add_obstacle_event' else 1)
        require(len(candidates) == count, f'{m.arch} {label}: unexpected tables {candidates}')
        vt = candidates[0]
        used.add(vt)
        require(slots(read, vt) == (size, once, body), f'{m.arch} {label} mismatch')
        result.append((pc, vt, once, body))
    return result


def render(history):
    return render_rows(list(elf_tables()), history)


def render_rows(rows, history, *, events=False):
    versions = load()[0] if history else {TARGET: images()}
    for version, slices in versions.items():
        checked = {arch: mac_tables(m, rows, events=events) for arch, m in slices.items()}
        print(f'{version} verified {len(rows)} pairs of named slots in each of {len(checked)} slices')
        if version == TARGET:
            mac = checked
    columns = ['module', 'owner', 'method', 'ordinal', 'consumer', 'capture_bytes']
    for platform in ('linux', 'android', 'mac_x86_64', 'mac_arm64'):
        columns.extend(f'{platform}_{field}' for field in ('caller', 'vt', 'once', 'body'))
    lines = ['\t'.join(columns)]
    for i, (key, n, role, size, linux, android) in enumerate(rows):
        groups = (linux, android, mac['x86_64'][i], mac['arm64'][i])
        lines.append('\t'.join([*key, str(n), role, str(size), *(hex(v) for row in groups for v in row)]))
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--write', action='store_true')
    choice.add_argument('--check', action='store_true')
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    data = render(args.history).encode()
    if args.write:
        OUT.write_bytes(data)
    else:
        require(OUT.read_bytes() == data, 'callback table differs')
    print(OUT.name, 'matches original registrations and references')
