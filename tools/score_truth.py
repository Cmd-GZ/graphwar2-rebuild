#!/usr/bin/env python3
"""Reproduce raw and Normal-mode scoring in the pinned Linux library.

SCEN runs the parser, evaluator, constructor, sampler, contact scan and scorer
from the ELF. The historical score_truth.tsv contains synthetic contacts and
remains frozen for the Windows probe. Only its input columns are reused here.
SYNTH intentionally replaces only 0x3c2bc0 to isolate the reduction arithmetic.
"""

import hashlib
import json
import struct

from unicorn.x86_const import UC_X86_REG_RDI

from evolutionator_oracle import Evolutionator
from linux_oracle import ROOT, fixture_mode

I64_MIN = 0x8000000000000000
KIND_OBSTACLE = I64_MIN + 0
KIND_HIT = I64_MIN + 1
KIND_DIST = I64_MIN + 2
KIND_ESI = I64_MIN + 3

DIST_SENTINEL = 1_000_000.0
PENALTY = 50_000_000.0
HIT_WEIGHT = 2_000_000.0
TEAM_UNKNOWN = 2

# ① SYNTH 用例：直接给结果项
#
# item = ("hit"|"dist"|"esi"|"obstacle", 参数)
#   hit  → (id)                         ⇒ kind MIN+1，payload = id
#   dist → (id, 距离)                    ⇒ kind MIN+2，item+0x14 = id，payload = f64
#   esi  → (n)                          ⇒ kind MIN+3，payload = n<<32
#   obstacle                            ⇒ kind MIN+0（被忽略）
#
# 队伍表：`teams` = {id: team}；`owner` = 射手（第 4 个参数 ecx）的 id。
# 期望值由 `formula()` 在 Python 里**按指令顺序重算**再与真值比位型 —— 两边独立。
# ---------------------------------------------------------------------------
SYNTH = [
    # case, v, step, limit, owner_id, teams, items
    ("Y01_empty_v1", 1, 0.5, 25, 101, {}, []),
    ("Y02_empty_v10", 10, 0.5, 25, 101, {}, []),
    ("Y03_empty_over_limit", 30, 0.5, 25, 101, {}, []),
    ("Y04_one_enemy_hit", 2, 0.5, 25, 101, {101: 0, 201: 1}, [("hit", 201)]),
    ("Y05_one_friendly_hit", 2, 0.5, 25, 101, {101: 0, 202: 0}, [("hit", 202)]),
    ("Y06_two_enemy_hits", 2, 0.5, 25, 101, {101: 0, 201: 1, 203: 1},
     [("hit", 201), ("hit", 203)]),
    ("Y07_enemy_minus_friendly", 2, 0.5, 25, 101, {101: 0, 201: 1, 202: 0},
     [("hit", 201), ("hit", 202)]),
    ("Y08_hit_plus_dist", 2, 0.5, 25, 101, {101: 0, 201: 1},
     [("hit", 201), ("dist", 201, 0.25)]),
    ("Y09_dist_only", 2, 0.5, 25, 101, {101: 0, 201: 1}, [("dist", 201, 0.125)]),
    ("Y10_friendly_dist_skipped", 2, 0.5, 25, 101, {101: 0, 202: 0},
     [("dist", 202, 0.125)]),
    ("Y11_unknown_team_hit", 2, 0.5, 25, 101, {101: 0}, [("hit", 201)]),
    ("Y12_unknown_both", 2, 0.5, 25, 101, {101: 2, 201: 2}, [("hit", 201)]),
    ("Y13_min_dist_two_items", 2, 0.5, 25, 101, {101: 0, 201: 1, 203: 1},
     [("dist", 201, 0.4), ("dist", 203, 0.1)]),
    ("Y14_esi_plus_hit", 2, 0.5, 25, 101, {101: 0, 201: 1},
     [("hit", 201), ("esi", 3)]),
    ("Y15_esi_no_hit", 2, 0.5, 25, 101, {101: 0}, [("esi", 3)]),
    ("Y16_esi_negative_total", 2, 0.5, 25, 101, {101: 0, 202: 0},
     [("hit", 202), ("esi", 3)]),
    ("Y17_esi_fine_step", 2, 0.01, 25, 101, {101: 0, 201: 1},
     [("hit", 201), ("esi", 7)]),
    ("Y18_obstacle_ignored", 2, 0.5, 25, 101, {101: 0}, [("obstacle",)]),
    ("Y19_all_kinds", 4, 0.5, 25, 101, {101: 0, 201: 1, 202: 0, 203: 1},
     [("obstacle",), ("hit", 201), ("hit", 202), ("dist", 203, 0.05), ("esi", 2)]),
    ("Y20_penalty_and_hit", 30, 0.5, 25, 101, {101: 0, 201: 1},
     [("hit", 201), ("dist", 201, 0.3)]),
    ("Y21_two_hits_plus_esi", 2, 0.5, 25, 101, {101: 0, 201: 1, 203: 1},
     [("hit", 201), ("hit", 203), ("esi", 5)]),
    ("Y22_dist_over_radius_value", 2, 0.5, 25, 101, {101: 0, 201: 1},
     [("dist", 201, 3.5)]),
]


# ---------------------------------------------------------------------------
# 真二进制侧：unicorn 直调 0x51a750
# ---------------------------------------------------------------------------
def formula(bits):
    """按 `0x51b063`–`0x51b108` 的指令顺序，把结果项折算成分数（**独立于二进制**重算）。"""
    v, step, limit, net, dist, esi = bits
    # 0x51b063 test r13d,r13d / mov eax,1 / cmovle eax,r13d ⇒ eax = (net<=0 ? net : 1)
    eax = net if net <= 0 else 1
    # 0x51b073 test esi,esi / cmove eax,r13d        ⇒ esi==0 时回到 net
    if esi == 0:
        eax = net
    acc = 0.0
    if eax > 0:
        acc = 0.0 - ((float(esi) * (step * 100.0)))
    total = float(eax) * HIT_WEIGHT + acc
    total = total - dist
    vv = float((v * v) & 0xFFFFFFFFFFFFFFFF)  # 0x51b0bd imul（64 位）
    total = total - vv / 100.0
    if v > limit:
        total = total + (-PENALTY)
    return total


def synth_items(spec):
    """SYNTH 用例的 items → 二进制侧的 32 字节记录列表。"""
    out = []
    for it in spec:
        if it[0] == "hit":
            out.append((KIND_HIT, it[1], 0, 0))
        elif it[0] == "dist":
            out.append((KIND_DIST, struct.unpack("<Q", struct.pack("<d", it[2]))[0], 0, it[1]))
        elif it[0] == "esi":
            out.append((KIND_ESI, (it[1] & 0xFFFFFFFF) << 32, 0, 0))
        elif it[0] == "obstacle":
            out.append((KIND_OBSTACLE, 0, 0, 0))
        else:
            raise SystemExit("未知 item：%r" % (it,))
    return out


def net_and_dist(spec, teams, owner_id):
    """按结果项算出 (带符号命中数, dist)：与 `formula` 分开写，避免同一处算两遍。"""
    net = 0
    dist = DIST_SENTINEL
    for it in spec:
        if it[0] == "hit":
            net += -1 if friendly(teams.get(it[1], TEAM_UNKNOWN), teams.get(owner_id, TEAM_UNKNOWN)) else 1
        elif it[0] == "dist":
            d = it[2]
            if not friendly(teams.get(it[1], TEAM_UNKNOWN), teams.get(owner_id, TEAM_UNKNOWN)):
                dist = min(dist, d)
    return net, dist


def expected_eax(net, esi):
    """sret `+0x10` 写的是 `%eax`（`0x51b111`），esi != 0 且 net > 0 时被夹成 1。"""
    if esi != 0 and net > 0:
        return 1
    return net


def friendly(entity_team, shooter_team):
    """`0x51ae21`–`0x51ae4a`：实体队 2 / 射手队 2 是特例，其余比最低位。"""
    if entity_team == TEAM_UNKNOWN:
        return shooter_team == TEAM_UNKNOWN
    if shooter_team == TEAM_UNKNOWN:
        return False
    return (entity_team ^ shooter_team) & 1 == 0


def _fmt_item(it):
    if it[0] == "hit":
        return "hit(%d)" % it[1]
    if it[0] == "dist":
        return "dist(%d,%.6g)" % (it[1], it[2])
    if it[0] == "esi":
        return "esi(%d)" % it[1]
    return "obstacle()"


def bits(x):
    return struct.pack('>d', x).hex()


def synthetic():
    rows = []
    for name, size, step, limit, owner, teams, spec in SYNTH:
        e = Evolutionator()
        records = synth_items(spec)
        buf = e.vector(len(records), b''.join(struct.pack('<QQII8x', *it) for it in records))
        e.hook(0x3c2bc0, lambda uc: e.wr(uc.reg_read(UC_X86_REG_RDI), buf))
        units = [(k, 0., 0., .5, t if t != TEAM_UNKNOWN else None) for k, t in teams.items()]
        r = e.run(name, units, tags=[(17, 0.)] * size, step=step, limit=limit, key=owner)
        score, dist, hits, count = r['evaluation']
        net, distance = net_and_dist(spec, teams, owner)
        assert count == sum(it[1] for it in spec if it[0] == 'esi')
        assert hits == expected_eax(net, count) & 0xffffffff and bits(distance) == dist, name
        assert score == bits(formula((size, step, limit, net, distance, count))), name
        team_text = ','.join('%d:%d' % kv for kv in sorted(teams.items()))
        items = ' '.join(_fmt_item(it) for it in spec)
        rows.append([name, size, step, limit, owner, team_text, items, net, score, dist, hits, count])
    return rows


def parse_and_shift(text, x, y, flip):
    e = Evolutionator()
    expr, result, cursor = e.alloc(24), e.alloc(24), e.alloc(8)
    raw = text.encode()
    e.wr(expr, e.vector(len(raw), raw))
    e.invoke(0x4ed670, result, expr, max_steps=30000000)
    length, data = e.rq(result + 16), e.rq(result + 8)
    tokens = [(e.rq(p), struct.unpack('<d', e.rd(p + 8, 8))[0] if e.rq(p) == 17 else 0.)
              for p in range(data, data + length * 16, 16)]
    e.wq(cursor, 0)
    e.invoke(0x4eb9d0, result, cursor, xmm=[-x if flip else x, 0., 0.])
    return tokens, [(3, 0.), *tokens, (17, y - e.xmm_get(0))]


def frozen_bytes(name):
    scope = json.loads((ROOT / 'fixtures/windows_normal_fitness_truth.json').read_bytes())['frozen_fixture_scope']
    data = (ROOT / 'fixtures' / name).read_bytes()
    # Windows recorded these hashes with CRLF, Git checks out LF on Linux.
    lf = data.replace(b'\r\n', b'\n')
    crlf = lf.replace(b'\n', b'\r\n')
    assert data in (lf, crlf) and hashlib.sha256(crlf).hexdigest() == scope[name + '_sha256'], name
    return lf

def scenarios():
    frozen = frozen_bytes('score_truth.tsv')
    rows = []
    for line in frozen.decode().splitlines():
        if not line.startswith('S'):
            continue
        fields = line.split('\t')[:11]
        name, size, text, x, y, flip, step, limit, owner, team, entities = fields
        x, y, owner, team, flip = float(x), float(y), int(owner), int(team), int(flip)
        # S15 specifies direction independently. Swap *both* teams to match it.
        # Byte 2 means a missing table entry, including the shooter in S11.
        def orient(byte):
            return None if byte == TEAM_UNKNOWN else byte ^ int(team != flip and team != TEAM_UNKNOWN)

        units = [(owner, x, y, .5, orient(team))]
        for entity in filter(None, entities.split(';')):
            k, tx, ty, radius, t, _ = entity.split(',')
            units.append((int(k), float(tx), float(ty), float(radius), orient(int(t))))
        raw, shifted = parse_and_shift(text, x, y, flip)
        assert len(raw) == int(size)
        args = dict(units=units, limit=int(limit), key=owner, step=float(step), active=[owner])
        direct = Evolutionator().run(name, tags=raw, **args)
        normal = Evolutionator().run(name, tags=shifted, **args)
        events = json.dumps(direct['events'], separators=(',', ':'))
        rows.append([*fields, events, *direct['evaluation'], *normal['evaluation']])
    return rows


def tsv(rows):
    return ''.join('\t'.join(map(str, row)) + '\n' for row in rows).encode()


def main():
    write = fixture_mode(__doc__)
    expected = b''.join(frozen_bytes('score_truth_synth.tsv').splitlines(keepends=True)[6:])
    isolated = synthetic()
    if tsv(isolated) != expected:
        raise SystemExit('Frozen synthetic score reduction differs from 0x51a750')
    path = ROOT / 'fixtures/score_scenarios.tsv'
    header = ('# ELF 0x4ed670 + 0x4eb9d0, 0x51eb90 -> 0x51a750 -> 0x3c2bc0. No injected results.\n'
              '# Inputs from score_truth.tsv. The s/t label has no field in the native shot input.\n'
              'case\tv\tfunc\tx0\ty0\tflip\tstep\tlimit\tshooter_id\tshooter_team\tentities\t'
              'raw_events\tscore_bits\tdist_bits\thits\tesi\tnormal_score_bits\tnormal_dist_bits\t'
              'normal_hits\tnormal_esi\n')
    rows = scenarios()
    raw = header.encode() + tsv(rows)
    if write:
        path.write_bytes(raw)
    elif raw != path.read_bytes():
        raise SystemExit('Native Linux scoring differs from ' + path.name)
    print(f'Linux ELF: {len(isolated)} synthetic reductions, {len(rows)} raw and shifted scenarios')


if __name__ == '__main__':
    main()
