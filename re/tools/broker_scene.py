#!/usr/bin/env python3
"""Drive Battle and Global in two isolated clients with synthetic loopback rooms."""
import argparse
import json
from pathlib import Path

from godot_pair import ROOT, REPO_ROOT, pair, isolated_home
from logger_scene import observe_output

SCRIPT = ROOT / 'tools/broker_scene.gd'
PROXY = 'http://127.0.0.1:41262'
ADDRESS = '127.0.0.1:41261'
CONNECT = 'CONNECT graphwar.com:443 HTTP/1.1'
GET = 'GET /graphwar_II_ip.txt HTTP/1.1'
VERSION = b'\x005{"VersionInfo":{"version":"2.0.60","system":"linux"}}'


def run(home, cmd, test):
    env = isolated_home(home)
    env.pop('GW2_BROKER_ADDR', None)
    env.pop('GW2_BROKER_URL', None)
    for key in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'):
        env[key] = env[key.upper()] = 'localhost,127.0.0.1' if key == 'no_proxy' else PROXY
    if test in ('success', 'short', 'bad'):
        env['GW2_BROKER_URL'] = PROXY + '/graphwar_II_ip.txt'
    elif test == 'proxy':
        # Rebuild headless disables discovery unless explicitly enabled. Use the
        # same URL here. broker_cli_probe.py checks the desktop default separately.
        env['GW2_BROKER_URL'] = 'https://graphwar.com/graphwar_II_ip.txt'
    env['GW2_BROKER_TEST'] = test
    args = ['--broker-address=' + ADDRESS] if test in ('direct', 'closed') else []
    lines, body = observe_output(home, cmd, SCRIPT, env, 'broker', args)
    assert b'graphwar_server_broker_handler.rs:' not in body
    assert b'server_broker_request_connection.rs:' not in body
    reads = [line for line in lines if 'server_broker_request_connection.rs:' in line]
    closed = '[UTC] src/server_broker_request_connection.rs:100 - Failed to read tcp_stream. Connection Lost'
    assert reads == ([closed] if test in ('direct', 'success') else []), reads
    rows = [json.loads(s[6:]) for s in lines if s.startswith('ROOMS ')]
    messages = [s for s in lines if 'graphwar_server_broker_handler.rs:' in s]
    hello = [bytes.fromhex(s[6:]) for s in lines if s.startswith('HELLO ')]
    directory = [s[4:] for s in lines if s.startswith('DIR ')]
    print(home.name, len(rows), "frames", messages, directory, flush=True)
    assert directory == ([] if test in ('direct', 'closed') else [CONNECT if test == 'proxy' else GET])
    assert hello == ([VERSION] if test in ('direct', 'success') else [])
    if test in ('direct', 'success'):
        assert len(rows) == 10 and not messages
        assert rows[2] == ['update', [['Beta', '  4  ', False], ['Renamed', '  8  ', True]], True]
        assert rows[-1] == ['closed', [], False]
    else:
        assert rows == [[test, [], False]]
        prefix = '[UTC] src/graphwar_server_broker_handler.rs:'
        expected = {
            'proxy': '83 - Failed to get global server address.',
            'short': '78 - Failed to get global server address.',
            'bad': '73 - Failed to parse global server address: bad host:80.',
            'closed': f'62 - Failed to connect to broker at {ADDRESS}.',
        }
        assert messages == [prefix + expected[test]], messages
    return rows, messages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    check_rooms(args.client)


def check_rooms(project):
    with pair(project) as (work, original, client):
        for test in ('direct', 'closed', 'proxy'):
            expected = run(work / ('original-' + test), original, test)
            result = run(work / ('client-' + test), client, test)
            assert result == expected, test
            if test == 'direct':
                direct = expected
        assert run(work / 'client-success', client, 'success') == direct
        for test in ('bad', 'short'):
            run(work / ('client-' + test), client, test)


if __name__ == '__main__':
    main()
