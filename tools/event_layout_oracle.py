#!/usr/bin/env python3
"""Probe all 74 GraphwarEvent variants on Linux x86-64 and Android arm64.

No Rust source is read. Names, declaration order and arity come from the
independent serializer/dispatch ledger. Use field names from packet captures
when available. Emit only JSON, logical offsets and acceptance decisions.
Never compare pointers, unused union tails or structure padding.
"""
import copy
import ipaddress
import json
import struct
from collections import Counter

from client_connection_oracle import Connection, DI, DX, SI
from module_container_oracle import AndroidOracle, MAGIC, a64c
from event_codec_oracle import capture
from linux_oracle import ROOT, fixture_mode, jsonl

DIR = ROOT / 'fixtures'
OUT = DIR / 'event_layout_truth.jsonl'
HIGH = 1 << 63
INVALID = HIGH + 74
ENUM = {
    'game_state': 'Connecting Setup WaitingForFunctions CalculatingResults '
                  'SynchronizingResults ExecutingResults EndingGame Disconnected',
    'axis_mode': 'NoAxis OnlyMain EveryFive EveryUnit',
    'function_mode': 'NormalFunction DiffEqFunction',
    'turn_mode': 'SequentialTurns SimultaneousTurns',
    'time_mode': 'Timer30s Timer1m Timer2m Timer3m Timer5m TimerInf',
    'team': 'Team1 Team2',
    'effect_type': 'ExplosionEffect DeathEffect SparkEffect AshEffect',
}
OPTION = {'corrected_function', 'reason', 'turn_limit', 'rank'}
ADDR = '[2001:db8:303:40:501:688:7:8%42]:49153'


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def samples():
    # The synthetic examples fill the 16 gaps in these two excerpts. All
    # values below are then replaced with controlled, distinct markers.
    fields = {}
    for source in ('protocol_live_frames.jsonl', 'replay_event_frames.jsonl'):
        for raw in capture(source):
            (name, data), = json.loads(raw).items()
            fields.setdefault(name, data)
    fields.update(
        Tick=dict(current_tick=0),
        Subscribe=dict(subscriber_id=0, subscribed_event_type=''),
        ConnectionRemoved=dict(connection_id=0, reason=''),
        ConnectedToServer=dict(connection_id=0),
        VersionInfo=dict(version='', system=''),
        BanConnectionRequest=dict(player_connection_id=0, leader_connection_id=0))
    for request in ('ChangeTeam', 'RemovePlayer', 'AddSoldier', 'RemoveSoldier'):
        fields[request + 'Request'] = dict(player_id=0)
    lines = (DIR / 'protocol_field_recount.tsv').read_text().splitlines()[1:]
    order = sorted((int(tag), name, int(n)) for name, tag, n, *_ in
                   (line.split('\t') for line in lines))
    assert [tag for tag, _, _ in order] == list(range(74))
    for tag, name, n in order:
        data = fields.get(name, {})
        assert len(data) == n, (tag, name, n, data)
        yield tag, name, data


def leaves(obj, prefix=()):
    for key, value in obj.items():
        if isinstance(value, dict):
            yield from leaves(value, prefix + (key,))
        else:
            yield prefix + (key,), value


def parent(obj, path):
    for name in path[:-1]:
        obj = obj[name]
    return obj


def marker(key, value, i):
    if key in ENUM:
        return ENUM[key].split()[-1]
    if key in ('game_address', 'address'):
        return ADDR
    if key in ('r', 'g', 'b'):
        return 0xa7 + i
    if key in ('pos_x', 'pos_y', 'start_x', 'start_y', 'radius', 'end_x'):
        return i + 13.125
    if type(value) is bool:
        return True
    if key in ('corrected_function', 'reason') or isinstance(value, str):
        return f'样本{i}:{key}'
    return 0xd4b39271 + i


def variations(key, value):
    if key in ENUM:
        return [*ENUM[key].split(), 'other', 0, False]
    if key in ('game_address', 'address'):
        return ['127.0.0.1:0', '192.0.2.1:65535', '[::1]:9876',
                '[2001:DB8:0:1::2%3]:123', '[::ffff:127.0.0.1]:9', '[::]:65536',
                '[::1%eth0]:9', 'localhost:9876', '127.0.0.1', '192.0.2.1:65536', 0]
    if key in ('r', 'g', 'b'):
        return [-1, 0, 255, 256, 1.0, True]
    if type(value) is bool:
        return [False, 1, 'true']
    if isinstance(value, str):
        return ['', '空\n"\\', 0, False]
    if isinstance(value, float):
        return [-0.0, -7, 1.25, True, '2.5']
    return [-1, 0, 1 << 31, (1 << 32) - 1, 1 << 32, 1.0, True, '1']


class Layout:
    invalid_head = INVALID
    absent_string = HIGH

    def __init__(self):
        super().__init__()
        self.buf = self.alloc(4096)
        self.output = self.alloc(88)
        self.result = self.alloc(24)
        self.stats = Counter()

    def run(self, tag, text):
        data = text.encode() if isinstance(text, str) else text
        self.log_bytes = bytearray()
        assert len(data) < 4096
        self.wr(self.buf, data)
        self.wr(self.output, b'\xa5' * 88)
        ptr = self.output + 8
        self.decode(ptr, len(data))
        assert self.rd(ptr - 8, 8) == self.rd(ptr + 72, 8) == b'\xa5' * 8
        head = self.rq(ptr)
        if head == self.invalid_head:
            try:
                data.decode()
                line, payload = 1149, data
            except UnicodeDecodeError:
                line, payload = 1154, str(list(data)).encode()
            prefix = f'[2025-01-01 00:00:00 UTC] src/graphwar_event.rs:{line} - '
            assert self.log_bytes == prefix.encode() + b'Failed to deserialize ' + payload + b'.\n'
            self.stats['error'] += 1
            return None, None
        assert (head < HIGH if tag == 62 else head == HIGH + tag), (tag, text, head)
        assert not self.log_bytes
        raw = self.rd(ptr, 72)
        self.encode(ptr)
        n = self.rq(self.result + 16)
        assert 0 < n <= self.rq(self.result) < 4096
        self.stats['ok'] += 1
        return raw, self.rd(self.rq(self.result + 8), n).decode()

    def offset(self, key, value, raw, changes):
        if key in ENUM or type(value) is bool:
            # Identify a byte by following it through *every* enum member.
            domain = ENUM[key].split() if key in ENUM else [False, True]
            obs = [(i, changes[encode(v)]) for i, v in enumerate(domain)]
            hits = [p for p in range(72) if all(row[p] == i for i, row in obs)]
            # Uninitialized union tails can follow a two-valued field by
            # coincidence (Windows FunctionModeInfo). Substitute just the
            # candidate byte, then require the serializer to follow it.
            def wire(blob):
                self.wr(self.output + 8, blob)
                self.encode(self.output + 8)
                return self.rd(self.rq(self.result + 8), self.rq(self.result + 16))

            off, on = obs[0][1], obs[1][1]
            left, right = wire(off), wire(on)
            assert left != right
            hits = [p for p in hits
                    if wire(off[:p] + b'\x01' + off[p + 1:]) == right
                    and wire(on[:p] + b'\x00' + on[p + 1:]) == left]
        elif key in ('game_address', 'address'):
            pattern = ipaddress.IPv6Address(ADDR[1:ADDR.index('%')]).packed
            hits = [raw.index(pattern) - 4]
            p = hits[0]
            assert raw[p] == 1 and struct.unpack_from('<IIH', raw, p + 20) == (0, 42, 49153)
            v4 = changes[encode('192.0.2.1:65535')]
            assert v4[p] == 0 and v4[p + 2:p + 8] == b'\xc0\x00\x02\x01\xff\xff'
        elif isinstance(value, str):
            data = value.encode()
            hits = []
            for i in range(0, 49, 8):
                cap, ptr, n = struct.unpack_from('<QQQ', raw, i)
                if n == cap == len(data) and self.rd(ptr, n) == data:
                    hits.append(i)
        else:
            fmt = '<B' if key in ('r', 'g', 'b') else '<d' if type(value) is float else '<I'
            pattern = struct.pack(fmt, value)
            # Prior stack contents can repeat a marker in an unused tail.
            # Follow the field through a second accepted value as well.
            ctrl = 1.25 if fmt == '<d' else 255 if fmt == '<B' else 0xffffffff
            other = changes[encode(ctrl)]
            hits = [i for i in range(72) if raw.startswith(pattern, i)
                    and other.startswith(struct.pack(fmt, ctrl), i)]
            if key in OPTION:
                hits = [p - 4 for p in hits]
                assert struct.unpack_from('<I', raw, hits[0])[0] == 1
        assert len(hits) == 1, (key, value, hits)
        if key in OPTION:
            n = '<Q' if isinstance(value, str) else '<I'
            sentinel = struct.unpack_from(n, changes['null'], hits[0])[0]
            assert sentinel == (self.absent_string if isinstance(value, str) else 0), (key, sentinel)
        return hits[0]

    def inspect(self, tag, name, data):
        for i, (path, value) in enumerate(list(leaves(data))):
            parent(data, path)[path[-1]] = marker(path[-1], value, i)
        baseline = encode({name: data})
        raw, serialized = self.run(tag, baseline)
        assert baseline == serialized, (name, baseline, serialized)
        checks, offsets = {}, {}

        def case(text):
            assert text != baseline and text not in checks
            row, result = self.run(tag, text)
            # JSON true means byte-for-byte identity, null means rejection.
            checks[text] = True if text == result else result
            return row

        for path, value in leaves(data):
            key = path[-1]
            changes = {encode(value): raw}
            for other in variations(key, value) + [None]:
                if encode(other) == encode(value):
                    continue
                obj = copy.deepcopy(data)
                parent(obj, path)[key] = other
                row = case(encode({name: obj}))
                changes[encode(other)] = row
                if type(value) is int:
                    hi = 255 if key in ('r', 'g', 'b') else 0xffffffff
                    assert (row is not None) == ((type(other) is int and 0 <= other <= hi)
                                                 or (other is None and key in OPTION))
            obj = copy.deepcopy(data)
            del parent(obj, path)[key]
            row = case(encode({name: obj}))
            assert (row is not None) == (key in OPTION)
            offsets['.'.join(path)] = self.offset(key, value, raw, changes)
        if len(data) > 1:
            case(encode({name: dict(reversed(data.items()))}))
        case(encode({name: {**data, 'unknown': 42}}))
        case(encode({name: list(data.values())}))
        case(encode({name: None}))
        if data:
            key = next(iter(data))
            case(baseline[:-2] + ',' + encode(key) + ':' + encode(data[key]) + '}}')
        return dict(tag=tag, event=baseline, head=struct.unpack_from('<Q', raw)[0],
                    offsets=offsets, checks=list(checks.items()))


class LinuxLayout(Layout, Connection):
    def __init__(self):
        super().__init__()
        assert self.rq(0x9bafb0) == 0x5041b0 and self.rq(0x9bafb8) == 0x504500
        assert 0x5041b0 not in self.hook_funcs and 0x504500 not in self.hook_funcs

    def log_time(self, uc):
        self.wr(uc.reg_read(SI), struct.pack('<QQ', 1735689600, 0))
        return 0

    def log(self, uc):
        assert uc.reg_read(DI) == 1
        self.log_bytes.extend(self.rd(uc.reg_read(SI), uc.reg_read(DX)))
        return uc.reg_read(DX)

    def decode(self, event, n):
        self.invoke(0x5041b0, event, self.buf, n)

    def encode(self, event):
        self.invoke(0x504500, self.result, event)


class AndroidLayout(Layout, AndroidOracle):
    # ARM64 uses x8 for the indirect result. Supply clock and stdout only
    # for the error path. Keep the parser, formatting and return code intact.
    def _do_import(self, name):
        if name == 'clock_gettime':
            self.wr(self.uc.reg_read(a64c.UC_ARM64_REG_X1), struct.pack('<QQ', 1735689600, 0))
            return 0
        if name == 'write':
            assert self.uc.reg_read(a64c.UC_ARM64_REG_X0) == 1
            n = self.uc.reg_read(a64c.UC_ARM64_REG_X2)
            self.log_bytes.extend(self.rd(self.uc.reg_read(a64c.UC_ARM64_REG_X1), n))
            return n
        return super()._do_import(name)

    def decode(self, event, n):
        self.call(0x4691a4, (self.buf, n), sret=event, max_steps=1000000)
        assert self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC

    def encode(self, event):
        self.call(0x46947c, (event,), sret=self.result, max_steps=1000000)
        assert self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC



def main():
    write = fixture_mode(__doc__)
    oracle = LinuxLayout()
    arm = AndroidLayout()
    rows = []
    for tag, name, fields in samples():
        linux = oracle.inspect(tag, name, copy.deepcopy(fields))
        android = arm.inspect(tag, name, fields)
        assert linux == android, (tag, name)
        rows.append(linux)
    assert oracle.stats == arm.stats
    for data in (b'', b'{"NoSuchEvent":{}}', bytes([255, 254, 128])):
        for driver in (oracle, arm):
            assert driver.run(None, data) == (None, None)
    print('Linux and Android outputs agree, including three additional diagnostics')
    jsonl(OUT, rows, write)
    print(len(rows), 'variants', sum(len(x['offsets']) for x in rows), 'leaf offsets',
          sum(len(x['checks']) for x in rows), 'additional frames', dict(oracle.stats))


if __name__ == '__main__':
    main()
