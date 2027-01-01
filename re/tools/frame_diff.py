#!/usr/bin/env python3
"""tools/frame_diff.py —— 三层视觉对拍（L1 尺寸/主色 → L2 6x4 分区 → L3 逐像素）。

判据**不在这里定**：门槛写死在 `fixtures/frame_diff_thresholds.txt`（预注册，94 号），
本脚本只把那张表算出来，并在阈值处**原样引用**同一组常数（运行前核对门槛文件摘要）。

输入 = `tools/frame_capture.py` 的两份产物目录（各含 `frames/*.png` + `manifest.json`）。
输出 = 逐屏结论（TSV）+ 24 块明细（TSV）+ 完整 JSON（含噪声地板、差异 bbox）。

用法：

    python3 re/tools/frame_diff.py --orig <orig> --mine <mine> \
        --out <工作区>/summary.tsv --blocks-out <工作区>/blocks.tsv \
        --json <工作区>/frame_diff.json [--png <工作区>/frame_diff_heat.png]

省略 --screens 时按采集流程选全屏。显式指定时只核对选中的屏，每侧须各有三帧。
退出码 2 表示缺证或不可比，1 表示首帧未过门槛，0 仅表示所选首帧通过。
屏名来自采集计划，实际是否进入该页须另验。第 2、3 帧只记录同侧波动与对应帧差异。

依赖：Pillow + numpy（本机系统 `python3` 有；`.reference/venv` **没有** ⇒ 别用 venv 跑）。
"""
import argparse
import hashlib
import io
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from frame_flow import capture_mode, server_receipt, validate_flow

# ── 预注册门槛（`fixtures/frame_diff_thresholds.txt` §3；两边必须一致）───────────────
L1_MEAN_MAX = 2.0          # 每通道全局均值 |Δ| ≤ 2.0/255
L1_TOP_SHARE_PP = 2.0      # 第一主色占比差 ≤ 2.0 个百分点
L2_BLOCK_MEAN_MAX = 2.0    # 每块每通道均值 |Δ| ≤ 2.0/255
L3_DIFF_RATIO_MAX = 0.0010  # 差异像素比例 ≤ 0.10 %
L3_MAXDIFF_MAX = 8         # 最大通道差 ≤ 8/255
GRID_COLS, GRID_ROWS = 6, 4
EXPECT_W, EXPECT_H = 1920, 1160
THRESHOLDS_SHA = '9cc9fcda764b6c3dc7036c6cd2f1c049e0a2d44ed74b15745ff68f3ec4da2873'


def load(path):
    with Image.open(path) as img:
        return np.asarray(img.convert('RGB'), dtype=np.int16)


def top_color_count(arr):
    """第一主色 = 像素数最多的 RGB 三元组。"""
    packed = (arr[:, :, 0].astype(np.uint32) << 16) | \
             (arr[:, :, 1].astype(np.uint32) << 8) | arr[:, :, 2].astype(np.uint32)
    vals, counts = np.unique(packed, return_counts=True)
    i = int(np.argmax(counts))
    v = int(vals[i])
    return ((v >> 16) & 255, (v >> 8) & 255, v & 255), int(counts[i])


def blocks(arr):
    H, W = arr.shape[:2]
    out = []
    for r in range(GRID_ROWS):
        for c in range(GRID_COLS):
            y0, y1 = r * H // GRID_ROWS, (r + 1) * H // GRID_ROWS
            x0, x1 = c * W // GRID_COLS, (c + 1) * W // GRID_COLS
            out.append((r, c, arr[y0:y1, x0:x1]))
    return out


def build_exclude_mask(shape, rects):
    """把 `--exclude-rect x0,y0,x1,y1` 列表铺成布尔掩膜（`True` = **排除**、不计入 L3）。

    T76（2026-11-27）：只给 L3 用。理由写在 `fixtures/frame_capture_freeze_plan.txt` §2：
    光标列是**墙钟 1.0 s 周期**的闪烁元素（原版/我方相位逐运行随机），任何"按 tick 停帧"
    都钉不住它的相位 ⇒ 把它从 L3 的**计数区域**里排除，同时把"被排除掉的差异像素"单列报出。
    L1/L2 一行不动（它们仍然使用整幅图的均值和分块均值）。
    """
    m = np.zeros(shape[:2], dtype=bool)
    for r in rects or []:
        if len(r) != 4 or not all(math.isfinite(v) for v in r):
            raise ValueError("掩码须为四个有限坐标")
        x0, y0, x1, y1 = r
        if not (0 <= x0 < x1 <= shape[1] and 0 <= y0 < y1 <= shape[0]):
            raise ValueError("掩码超出画面或为空")
        x0, y0, x1, y1 = map(round, r)
        if x0 == x1 or y0 == y1:
            raise ValueError("掩码内没有像素")
        m[y0:y1, x0:x1] = True
    if m.all():
        raise ValueError("掩码覆盖全部像素")
    return m


def diff_stats(a, b, mask=None):
    d = np.abs(a - b)                      # HxWx3
    dmax = d.max(axis=2)
    diff_all = dmax > 0
    diff_px = int(diff_all.sum())
    total = dmax.size
    stats = {'diff_px': diff_px, 'total_px': total,
             'diff_ratio': diff_px / float(total),
             'max_channel_diff': int(dmax.max()) if diff_px else 0}
    if diff_px:
        ys, xs = np.nonzero(diff_all)
        stats['bbox'] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    else:
        stats['bbox'] = None
    if mask is not None:
        kept = diff_all & ~mask                  # 掩膜外（真正参与判定的那些像素）
        stats['masked_out_px'] = int((diff_all & mask).sum())
        stats['kept_px'] = int(kept.sum())
        stats['kept_total_px'] = int((~mask).sum())
        if not stats['kept_total_px']:
            raise ValueError("掩码外没有可比较的像素")
        stats['kept_ratio'] = stats['kept_px'] / stats['kept_total_px']
        if stats['kept_px']:
            ys, xs = np.nonzero(kept)
            stats['kept_bbox'] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
        else:
            stats['kept_bbox'] = None
    return stats, dmax


def mean_delta(a, b):
    # Subtract the integer sums before dividing. Round only for display.
    return np.abs(a.sum(axis=(0, 1)) - b.sum(axis=(0, 1))) / (a.shape[0] * a.shape[1])


def compare_screen(a_path, b_path, name, threshold_ok, exclude_rects=None):
    return compare_pixels(load(a_path), load(b_path), name, threshold_ok, exclude_rects)


def compare_pixels(a, b, name, threshold_ok, exclude_rects):
    row = {'screen': name,
           'size_orig': '%dx%d' % (a.shape[1], a.shape[0]),
           'size_mine': '%dx%d' % (b.shape[1], b.shape[0])}
    row['l1_size_ok'] = (a.shape == b.shape)
    row['l1_size_ok'] = row['l1_size_ok'] and a.shape[1] == EXPECT_W and a.shape[0] == EXPECT_H
    if a.shape != b.shape:
        row['verdict'] = '不可比（尺寸不同）'
        return row, None, None
    # ---- L1 ----
    dmean = mean_delta(a, b)
    tc_a, pixels_a = top_color_count(a)
    tc_b, pixels_b = top_color_count(b)
    share_pp = 100 * abs(pixels_a - pixels_b) / (a.shape[0] * a.shape[1])
    row['l1_dmean'] = [float(x) for x in dmean]
    row['l1_dmean_max'] = float(dmean.max())
    row['l1_top_color'] = ['#%02X%02X%02X' % tc_a, '#%02X%02X%02X' % tc_b]
    row['l1_top_share_pp'] = share_pp
    l1_ok = (row['l1_size_ok'] and dmean.max() <= L1_MEAN_MAX
             and tc_a == tc_b and share_pp <= L1_TOP_SHARE_PP)
    row['l1_ok'] = bool(l1_ok)
    # ---- L2 ----
    blk_rows = []
    worst = None
    n_over = 0
    for (r, c, A), (_, _, B) in zip(blocks(a), blocks(b)):
        bd = mean_delta(A, B)
        st, _ = diff_stats(A, B)
        rec = {'screen': name, 'row': r, 'col': c,
               'dmean_rgb': [round(float(x), 3) for x in bd],
               'dmean_max': float(bd.max()),
               'diff_px': st['diff_px'], 'diff_ratio': round(st['diff_ratio'], 6),
               'max_channel_diff': st['max_channel_diff'],
               'bbox': st['bbox'],
               'over': bool(bd.max() > L2_BLOCK_MEAN_MAX)}
        blk_rows.append(rec)
        if rec['over']:
            n_over += 1
        if worst is None or rec['dmean_max'] > worst['dmean_max']:
            worst = rec
    row['l2_max_block_dmean'] = worst['dmean_max'] if worst else None
    row['l2_worst_block'] = '%d,%d' % (worst['row'], worst['col']) if worst else ''
    row['l2_blocks_over'] = n_over
    row['l2_ok'] = bool(n_over == 0)
    # ---- L3（只在 L1/L2 都过时才算数）----
    mask = build_exclude_mask(a.shape, exclude_rects) if exclude_rects else None
    st, dmax = diff_stats(a, b, mask)
    row['l3_diff_px'] = st['diff_px']
    row['l3_diff_ratio'] = st['diff_ratio']
    row['l3_total_px'] = st['total_px']
    row['l3_max_channel_diff'] = st['max_channel_diff']
    row['l3_bbox'] = st['bbox']
    if mask is not None:
        # T76：排除区之外的读数才是判定用的（`l3_diff_px/ratio/bbox` 变成"掩膜后"，
        # 原始读数另存 `l3_diff_px_raw/l3_diff_ratio_raw`，谁都不许悄悄丢）
        row['l3_diff_px_raw'] = st['diff_px']
        row['l3_diff_ratio_raw'] = st['diff_ratio']
        row['l3_masked_out_px'] = st['masked_out_px']
        row['l3_exclude_rects'] = ';'.join('%d,%d,%d,%d' % tuple(int(round(v)) for v in r)
                                           for r in exclude_rects)
        row['l3_diff_px'] = st['kept_px']
        row['l3_diff_ratio'] = st['kept_ratio']
        row['l3_total_px'] = st['kept_total_px']
        row['l3_bbox'] = st['kept_bbox']
    l3_ok = (row['l3_diff_ratio'] <= L3_DIFF_RATIO_MAX
             and st['max_channel_diff'] <= L3_MAXDIFF_MAX)
    row['l3_ok'] = bool(l3_ok)
    row['l3_evaluated'] = bool(l1_ok and row['l2_ok'])
    # ---- 判定 ----
    if not row['l1_size_ok']:
        row['verdict'] = '不过（L1 尺寸）'
    elif not row['l1_ok']:
        row['verdict'] = '不过（L1 主色/均值）'
    elif not row['l2_ok']:
        row['verdict'] = '不过（L2，%d 块超限）' % n_over
    elif l3_ok:
        row['verdict'] = '过'
    else:
        row['verdict'] = '不过（L3）'
    if threshold_ok is False:
        row['notes'] = '门槛文件 sha256 与脚本内常数不符'
    return row, blk_rows, dmax


def noise_floor(arrs, exclude_rects=None):
    """同一侧同一屏的多帧两两差异像素比例（**噪声地板**，不是门槛）。"""
    mask = build_exclude_mask(arrs[0].shape, exclude_rects) if (exclude_rects and arrs) else None
    ratios = []
    for i in range(len(arrs)):
        for j in range(i + 1, len(arrs)):
            if arrs[i].shape != arrs[j].shape:
                raise ValueError("同组帧尺寸不同")
            st, _ = diff_stats(arrs[i], arrs[j], mask)
            ratios.append(st.get('kept_ratio', st['diff_ratio']))
    return {'pairs': ratios,
            'max': max(ratios) if ratios else None,
            'mean': float(np.mean(ratios)) if ratios else None}


def read_run(directory, side):
    import frame_capture as capture

    path = Path(directory) / 'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict):
        raise ValueError(f'{side} 采集清单无效')
    flow = manifest.get('flow')
    if not isinstance(flow, str):
        raise ValueError(f'{side} 缺采集流程')
    try:
        screens = [name for name, _ in capture.steps_for(flow, side, obstacle_replay='obstacle_replay_sha256' in manifest)]
    except SystemExit as e:
        raise ValueError(str(e)) from e
    return manifest, screens


def check_capture(manifest, side):
    import frame_capture as capture

    flow = manifest['flow']
    if (manifest.get('ok') is not True
            or manifest.get('side') != side or 'error' in manifest
            or type(manifest.get('frames_per_screen')) is not int
            or manifest['frames_per_screen'] != capture.FRAMES_PER_SCREEN
            or type(manifest.get('msaa_2d_unsupported')) is not bool
            or not isinstance(manifest.get('game_args'), list)
            or not all(isinstance(arg, str) for arg in manifest['game_args'])
            or manifest.get('frame_gap_s') != capture.FRAME_GAP_S
            or not isinstance(manifest.get('renderer'), str) or not manifest['renderer'].strip()
            or ' - Using Device' not in manifest['renderer']
            or not isinstance(manifest.get('frames'), list)
            or not all(isinstance(f, dict) for f in manifest['frames'])):
        raise ValueError(f'{side} 采集失败或清单不完整')
    if 'settle_boot_s' in manifest or manifest.get('frame_clock') == 'monotonic':
        delay = manifest.get('settle_boot_s')
        if type(delay) not in (float, int) or not 0 <= delay < math.inf:
            raise ValueError(f'{side} 缺有效的开机等待时间')
    if flow == 'replay':
        obstacle = 'obstacle_replay_sha256' in manifest
        seeds = [capture.OBSTACLE_REPLAY] if obstacle else capture.SNAPSHOT_REPLAYS
        if (manifest.get('replays_seeded') != seeds or
                manifest.get('replay_sha256') != capture.frozen_digests(seeds) or
                (obstacle and manifest['obstacle_replay_sha256'] != capture.OBSTACLE_SHA256)):
            raise ValueError(f'{side} 回放样本与采集流程不符')


def checked_frames(directory, manifest, screen, *, frames=None):
    names = [f'{screen}_{i}.png' for i in (1, 2, 3)]
    records = [r for r in manifest['frames'] if r.get('screen') == screen or r.get('file') in names]
    if len(records) != 3:
        raise ValueError(f"{manifest['side']} {screen} 应有三条记录，实有 {len(records)} 条")
    folder = Path(frames) if frames else Path(directory) / 'frames'
    images = []
    for i, (rec, name) in enumerate(zip(records, names), 1):
        path = folder / name
        if (rec.get('screen') != screen or type(rec.get('index')) is not int
                or rec['index'] != i or rec.get('file') != name):
            raise ValueError(f'{path} 屏名、序号或文件名不符')
        data = path.read_bytes()
        if (type(rec.get('bytes')) is not int or len(data) != rec['bytes']
                or hashlib.sha256(data).hexdigest() != rec.get('sha256')):
            raise ValueError(f'{path} 字节数或摘要不符')
        stream = io.BytesIO(data)
        with Image.open(stream) as img:
            if img.format != 'PNG' or img.size != (EXPECT_W, EXPECT_H) or img.is_animated:
                raise ValueError(f'{path} 格式或尺寸不符 {img.format} {img.size}')
            img.verify()
        images.append(load(stream))
    return images


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--orig', required=True, help='原版一侧的产物目录（含 frames/ 与 manifest.json）')
    ap.add_argument('--mine', required=True, help='我方一侧的产物目录')
    ap.add_argument('--orig-frames', type=Path, help='原版 --shots 另存的截图目录')
    ap.add_argument('--mine-frames', type=Path, help='复原端 --shots 另存的截图目录')
    ap.add_argument('--out', required=True, help='逐屏结论 TSV')
    ap.add_argument('--blocks-out', default=None, help='24 块明细 TSV')
    ap.add_argument('--json', default=None, help='完整 JSON')
    ap.add_argument('--png', default=None, help='差异热图（只给人看，不入库）')
    ap.add_argument('--screens', help='逗号分隔的屏名，默认按流程全部比较')
    # T76（2026-11-27，**只加不删**）：把"墙钟闪烁元素"的列从 L3 计数里排除
    ap.add_argument('--exclude-rect', action='append', default=[],
                    help='T76：排除矩形 `x0,y0,x1,y1`（可给多次），只影响 L3 计数区域；'
                         '原始读数另存 l3_diff_px_raw/l3_diff_ratio_raw。'
                         '取值见 fixtures/frame_capture_freeze_plan.txt §2')
    ap.add_argument('--note', action='append', default=[],
                    help='写进两个 TSV 顶部的 `#` 注释行（来历/复跑命令），可给多次')
    ap.add_argument('--thresholds', default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'fixtures', 'frame_diff_thresholds.txt'),
        help='预注册门槛文件（脚本会核对 sha256）')
    args = ap.parse_args(argv)

    threshold_ok = None
    try:
        sha = hashlib.sha256(Path(args.thresholds).read_bytes()).hexdigest()
        threshold_ok = (sha == THRESHOLDS_SHA)
        if not threshold_ok:
            print('[frame_diff] ⚠ 门槛文件 sha256 = %s ≠ 脚本内 %s' % (sha, THRESHOLDS_SHA),
                  file=sys.stderr)
    except OSError as e:
        print(f'[frame_diff] 无法读取门槛文件 {e}', file=sys.stderr)

    screens = [s.strip() for s in args.screens.split(',')] if args.screens is not None else []
    errors = []
    timing, exclude_rects = {}, []
    renderer = script = mode = None
    try:
        for chunk in args.exclude_rect:
            for rect in chunk.split(';'):
                exclude_rects.append(tuple(float(v) for v in rect.split(',')))
        if exclude_rects:
            build_exclude_mask((EXPECT_H, EXPECT_W), exclude_rects)
    except (ValueError, OverflowError) as e:
        errors.append(f'--exclude-rect {e}')
    if threshold_ok is not True:
        errors.append('预注册门槛文件缺失或摘要不符')
    try:
        capture_runs = {}
        for folder, side in ((args.orig, 'original'), (args.mine, 'ours')):
            try:
                capture_runs[side], planned = read_run(folder, side)
                if args.screens is None and not screens:
                    screens = planned
            except (OSError, ValueError) as e:
                errors.append(str(e))
        if len(capture_runs) != 2:
            raise ValueError('采集清单不齐')
        orig, mine = capture_runs['original'], capture_runs['ours']
        if not screens or not all(screens) or len(set(screens)) != len(screens):
            screens = []
            raise ValueError('--screens 需要非空且不重复的屏名')
        for side, manifest in capture_runs.items():
            check_capture(manifest, side)
        for key in ('flow', 'renderer', 'msaa_2d_unsupported', 'game_args', 'settle_boot_s'):
            if orig.get(key) != mine.get(key):
                raise ValueError(f'两侧 {key} 不符')
        timing = {m['side']: validate_flow(m, screens) for m in (orig, mine)}
        if timing['original']['endgame_wait'] != timing['ours']['endgame_wait']:
            raise ValueError('结算等待时间不符')
        mode = capture_mode(orig, screens)
        if mode != capture_mode(mine, screens):
            raise ValueError('两侧运行或停帧条件不同')
        renderer = orig['renderer']
        script = server_receipt(args.orig, orig, screens)
        if script != server_receipt(args.mine, mine, screens):
            raise ValueError('两侧对局剧本或已发阶段不同')
        if orig['flow'] == 'replay' and orig['replays_seeded'] != mine['replays_seeded']:
            raise ValueError('两侧回放样本不同')
    except (OSError, ValueError) as e:
        errors.append(str(e))
    run_error = ' / '.join(errors)
    if run_error:
        print('[frame_diff] 未执行 ' + run_error, file=sys.stderr)

    results, all_blocks, report = [], [], {'thresholds_sha': THRESHOLDS_SHA,
                                           'thresholds_ok': threshold_ok,
                                           'thresholds': {
                                               'l1_mean_max': L1_MEAN_MAX,
                                               'l1_top_share_pp': L1_TOP_SHARE_PP,
                                               'l2_block_mean_max': L2_BLOCK_MEAN_MAX,
                                               'l3_diff_ratio_max': L3_DIFF_RATIO_MAX,
                                               'l3_maxdiff_max': L3_MAXDIFF_MAX,
                                               'grid': [GRID_COLS, GRID_ROWS]},
                                           'screens': {}}
    report.update(errors=errors, requested=screens, compared_index=1,
                  screen_state='unverified', renderer=renderer, timing=timing,
                  server=script if not run_error else None,
                  mode=mode if not run_error else None)
    for s in screens:
        try:
            if run_error:
                raise ValueError(run_error)
            if s not in planned:
                raise ValueError(f'{s} 不属于采集流程')
            fo = checked_frames(args.orig, orig, s, frames=args.orig_frames)
            fm = checked_frames(args.mine, mine, s, frames=args.mine_frames)
            row, blk, dmax = compare_pixels(fo[0], fm[0], s, threshold_ok, exclude_rects)
            row['paired_diff_px'] = [int(np.count_nonzero(np.any(a != b, axis=2)))
                                     for a, b in zip(fo, fm, strict=True)]
            row['noise_floor_orig'] = noise_floor(fo, exclude_rects)
            row['noise_floor_mine'] = noise_floor(fm, exclude_rects)
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as e:
            if not run_error:
                errors.append(f'{s}: {e}')
            row = dict(screen=s, verdict='未执行（缺证或不可比）', reason=str(e))
            results.append(row)
            report['screens'][s] = row
            print(f'[frame_diff] {s} 未执行 {e}', file=sys.stderr)
            continue
        for k in ('noise_floor_orig', 'noise_floor_mine'):
            row[k.replace('noise_floor_', 'noise_max_')] = row[k]['max']
            row[k.replace('noise_floor_', 'noise_mean_')] = row[k]['mean']
        results.append(row)
        if blk:
            all_blocks.extend(blk)
        report['screens'][s] = row
        # 热图（附加产物，不入库）
        if args.png and dmax is not None:
            heat = np.zeros((dmax.shape[0], dmax.shape[1], 3), dtype=np.uint8)
            m = dmax > 0
            heat[..., 0] = np.where(m, np.clip(dmax * 8, 0, 255), 0).astype(np.uint8)
            heat[..., 1] = np.where(m, 40, 0).astype(np.uint8)
            Image.fromarray(heat).save(args.png.replace('.png', '_%s.png' % s))
        print('[frame_diff] %-5s %s  跨侧差异 %.3f%%  max|Δ|=%d  L2 超限 %d 块  噪声地板 原版 %.3f%% / 我方 %.3f%%'
              % (s, row['verdict'], row.get('l3_diff_ratio', 0) * 100,
                 row.get('l3_max_channel_diff', 0), row.get('l2_blocks_over', 0),
                 (row.get('noise_max_orig') or 0) * 100, (row.get('noise_max_mine') or 0) * 100),
              file=sys.stderr)

    cols = ['screen', 'verdict', 'l1_size_ok', 'l1_ok', 'l1_dmean_max', 'l1_dmean',
            'l1_top_color', 'l1_top_share_pp', 'l2_ok', 'l2_blocks_over',
            'l2_max_block_dmean', 'l2_worst_block', 'l3_evaluated', 'l3_diff_px',
            'l3_diff_ratio', 'l3_max_channel_diff', 'l3_bbox', 'noise_max_orig',
            'noise_max_mine',
            # T76 追加列（不给 --exclude-rect 时这四列留空 ⇒ 老消费方不受影响）
            'l3_diff_px_raw', 'l3_diff_ratio_raw', 'l3_masked_out_px', 'l3_exclude_rects', 'l3_total_px', 'paired_diff_px']
    notes = list(args.note) + ['门槛 = fixtures/frame_diff_thresholds.txt sha256 %s（预注册）' % THRESHOLDS_SHA]
    notes.append('只判定所选屏的首帧。paired_diff_px 另列三帧未遮罩的差异像素数。实际页未验证。')
    if renderer:
        notes.append('实际渲染器 ' + renderer)
        notes.append('仅比较所录像素。停帧方案和画面标签不证明双方处于相同 tick。')
        if 'OpenGL' not in renderer or 'llvmpipe' not in renderer:
            notes.append('使用同一套像素门槛。实际渲染环境与预注册的 OpenGL llvmpipe 条件不同。')
    for side, receipt in timing.items():
        notes.append(f"{side} 相对时间 {receipt['time_status']}")
    if errors:
        notes.append('存在未执行项。' + ' / '.join(errors))
    with open(args.out, 'w') as f:
        for n in notes:
            f.write('# %s\n' % n)
        f.write('\t'.join(cols) + '\n')
        for r in results:
            vals = []
            for c in cols:
                v = r.get(c, '')
                if isinstance(v, list):
                    v = ','.join(str(x) for x in v)
                vals.append(str(v))
            f.write('\t'.join(vals) + '\n')
    print('[frame_diff] TSV -> %s' % args.out, file=sys.stderr)

    if args.blocks_out:
        bcols = ['screen', 'row', 'col', 'dmean_max', 'dmean_rgb', 'diff_px',
                 'diff_ratio', 'max_channel_diff', 'over', 'bbox']
        with open(args.blocks_out, 'w') as f:
            for n in notes:
                f.write('# %s\n' % n)
            f.write('\t'.join(bcols) + '\n')
            for r in all_blocks:
                vals = []
                for c in bcols:
                    v = r.get(c, '')
                    if isinstance(v, list):
                        v = ','.join(str(x) for x in v)
                    vals.append(str(v))
                f.write('\t'.join(vals) + '\n')
        print('[frame_diff] blocks TSV -> %s' % args.blocks_out, file=sys.stderr)

    status = 2 if errors or not results else int(any(r['verdict'] != '过' for r in results))
    report['exit_code'] = status
    report['compared'] = [r['screen'] for r in results if 'l1_ok' in r]
    report['not_compared'] = [r['screen'] for r in results if 'l1_ok' not in r]
    if args.json:
        with open(args.json, 'w') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        print('[frame_diff] JSON -> %s' % args.json, file=sys.stderr)
    print('[frame_diff] 比较范围为首帧像素，实际页未验证。', file=sys.stderr)
    return status


if __name__ == '__main__':
    sys.exit(main())
