#!/usr/bin/env python3
"""Verify --server-port through real Linux lobby and campaign button clicks.

Use a private X display, a fresh profile per process and a loopback broker.
Observe only sockets owned by the launched game. Never join a public room.
"""
import argparse
import os
from pathlib import Path
import socket
import tempfile
import time

from broker_cli_probe import listener
import frame_capture as frames


def ports(pid):
    """Collect endpoints of this game process, including its self-connection."""
    proc = Path('/proc') / str(pid)
    sockets = set()
    for entry in (proc / 'fd').iterdir():
        try:
            target = os.readlink(entry)
        except FileNotFoundError:
            continue
        if target.startswith('socket:['):
            sockets.add(target[8:-1])
    result = []
    for line in (proc / 'net/tcp6').read_text().splitlines()[1:]:
        fields = line.split()
        if fields[9] in sockets:
            result.append((fields[1], fields[2], fields[3]))
    return result


def check(side, mode, display, temp):
    tag = side + '-' + mode
    with listener() as broker, socket.socket(socket.AF_INET6) as reservation:
        reservation.bind(('::', 0))
        port = reservation.getsockname()[1]
        args = ['--audio-driver', 'Dummy', '--rendering-method', 'gl_compatibility', '--',
                '--broker-address', '127.0.0.1:%d' % broker.getsockname()[1],
                '--broadcast-port=0']
        if mode == 'campaign':
            args += ['--server-port=%d' % port]
            clicks = [frames.CAMPAIGN_BTN, frames.LEVEL_NODE_0, frames.START_BTN]
        else:
            args += ['--server-port', str(port)]
            clicks = [frames.MENU_PLAY, frames.LAN_CREATE_GAME]
        log = temp / (tag + '.log')
        proc, env, title, output = frames.start_game(
            side, display, str(temp / tag), log, args)
        try:
            if not frames.wait_window(display, env, title, seconds=15):
                raise RuntimeError('no game window')
            time.sleep(1.7)
            for button in clicks[:-1]:
                frames.click(env, button, 1.4)
            endpoint = '0' * 32 + ':%04X' % port
            local = '0' * 25 + '1000000:%04X' % port  # ::1 in /proc/net/tcp6
            assert not any(addr == endpoint for addr, _, _ in ports(proc.pid))
            reservation.close()
            frames.click(env, clicks[-1], 0.3)
            deadline = time.monotonic() + 6
            while True:
                rows = ports(proc.pid)
                listening = any(a == endpoint and state == '0A' for a, _, state in rows)
                loop = any(a == local and state == '01' and (b, a, '01') in rows
                           for a, b, state in rows)
                if listening and loop:
                    print(f'{tag} [::]:{port} listening, [::1] self-connection', flush=True)
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'{tag} wanted {port}, got {rows}')
                time.sleep(0.1)
        except Exception:
            print(log.read_text(errors='replace')[-700:])
            raise
        finally:
            frames.kill_proc(proc)
            output.close()
        with socket.socket(socket.AF_INET6) as released:
            released.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            released.bind(('::', port))
            released.listen()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--display-num', default=177, type=int)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        xvfb, display, env, output = frames.start_xvfb(args.display_num, temp / 'xvfb.log')
        try:
            if not frames.wait_display(display, env):
                raise RuntimeError('private Xvfb not ready')
            for mode in ('host', 'campaign'):
                for side in ('original', 'ours'):
                    check(side, mode, display, temp)
        finally:
            frames.kill_proc(xvfb)
            output.close()


if __name__ == '__main__':
    main()
