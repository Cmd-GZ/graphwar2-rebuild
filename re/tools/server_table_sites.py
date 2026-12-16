"""Typed insert, reserve and removal sites reached from the server connection manager."""

from value_sites import check_sites

CONN = 'graphwarrust::graphwar_server_connection_handler::ConnectionInfo'
IP = 'core::net::ip_addr::IpAddr'
PAIRS = (f'u32, {IP}', f'u32, {CONN}', 'u32, u32', f'{IP}, ()')
INSERT = (0x43f390, 0x440b50, 0x442330, 0x43f550)
RESERVE = (0x4929d0, 0x48ef80, 0x4935d0, 0x48c9d0)
REMOVE = (0x486270, 0x4864d0, 0x486bc0)
SITES = {
    INSERT[0]: {0x45b1a0: 0x45b020},
    INSERT[1]: {0x45b1e6: 0x45b020},
    INSERT[2]: {0x3e34f1: 0x3e2830, 0x3e3720: 0x3e2830, 0x454bc7: 0x454b40,
                0x4550bc: 0x455090, 0x45b48f: 0x45b020, 0x473a67: 0x4739c0, 0x474b65: 0x474a10},
    INSERT[3]: {0x45af72: 0x45ad30},
    RESERVE[0]: {0x43f525: INSERT[0]},
    RESERVE[1]: {0x440d00: INSERT[1]},
    RESERVE[2]: {0x4424a4: INSERT[2]},
    RESERVE[3]: {0x43f78e: INSERT[3]},
    REMOVE[0]: {0x45a9e1: 0x45a7b0},
    REMOVE[1]: {0x45a8fe: 0x45a7b0},
    REMOVE[2]: {0x4544d6: 0x454420, 0x454bed: 0x454b40, 0x454ec0: 0x454e80,
                0x4550e2: 0x455090, 0x4552a1: 0x455250, 0x45a982: 0x45a7b0},
}
# Order in the code, including the alternate error path, not a trace of one packet.
TICK = ('ban', INSERT[0], INSERT[1], 'clock', 'read', 'remote', INSERT[2], 'remote', 'clock')
CLOSE = (REMOVE[1], REMOVE[2], 'ban', REMOVE[0])
BAN = ('ban', INSERT[3])


def names():
    for a, pair in zip(INSERT, PAIRS):
        yield a, f'<hashbrown::map::HashMap<{pair}, std::hash::random::RandomState>>::insert'
    for a, pair in zip(RESERVE, PAIRS):
        yield a, f'<hashbrown::raw::RawTable<({pair})>>::reserve_rehash'
    for a, pair in zip(REMOVE, PAIRS):
        yield a, f'<hashbrown::raw::RawTable<({pair})>>::remove_entry'


def validate(ctx):
    check_sites(ctx, SITES, RESERVE)
    direct, _, _ = ctx.index()
    for target, sites in [(0x46d040, (0x45b3a1, 0x45b541)), (0x3d86a0, (0x45b40b,)),
                          (0x3dee00, (0x45b480, 0x45b4fd)), (0x46d260, (0x45b116,))]:
        if sorted(x for x in direct[target] if ctx.fde_extent(x)[0] == 0x45b020) != list(sites):
            raise ValueError(f'server connection calls to {target:#x}')
    return dict(names())


def check_android(vm):
    targets = dict(zip((*INSERT, *RESERVE, *REMOVE),
                       (0x465648, 0x463310, 0x466d68, 0x464c08, 0x3d223c, 0x3d4090,
                        0x3cf7f0, 0x3c7ce8, 0x3c673c, 0x3c6020, 0x3c71a4)))
    targets.update(ban=0x4a3240, clock=0x4a34c4, read=0x45c51c, remote=0x3e3ad0)
    for base, end, expected in [(0x48c644, 0x48cd48, TICK), (0x48bd30, 0x48c02c, CLOSE),
                                (0x48c32c, 0x48c644, BAN),
                                *[(targets[i], targets[i]+length, (r,)) for i, r, length in
                                  zip(INSERT, RESERVE, (488, 520, 428, 664))]]:
        calls = []
        for pc in range(base, end, 4):
            w = int.from_bytes(vm.rd(pc, 4), 'little')
            if w >> 26 == 0x25:
                t = pc + (((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) * 4
                if t in targets.values():
                    calls.append(t)
        if calls != [targets[k] for k in expected]:
            raise ValueError(f'{base:#x} Android targets {calls}')


def check_mac(image):
    from macos_closures import direct_calls

    targets = {}
    for k, prefix in names():
        name, = [n for n in image.names if n == prefix or n.startswith(prefix + '::<')]
        targets[k] = image.one(name)
    for k, suffix in [('ban', '::GraphwarBanList>'), ('clock', '::GraphwarTickHandler>'),
                      ('read', '::GraphwarStreamBuffer>::read_event'),
                      ('remote', '::GraphwarRemoteEventHandler>::handle_client_remote_event')]:
        name, = [n for n in image.names if n.endswith(suffix)
                 and (k not in ('ban', 'clock') or '::get_module_wk::<' in n)]
        targets[k] = image.one(name)
    for method, sequence in [('tick', TICK), ('handle_connection_removed_event', CLOSE),
                             ('handle_ban_connection_request_event', BAN)]:
        name, = [n for n in image.names if n.endswith('::GraphwarServerConnectionHandler>::' + method)]
        actual = [t for _, t in direct_calls(image, image.one(name)) if t in targets.values()]
        if actual != [targets[k] for k in sequence]:
            raise ValueError(f'{name} unexpected calls {actual}')
    for i, r in zip(INSERT, RESERVE):
        if [t for _, t in direct_calls(image, targets[i]) if t in targets.values()] != [targets[r]]:
            raise ValueError(f'{i:#x} reserve_rehash')
