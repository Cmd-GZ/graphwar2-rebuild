"""Construct and drop three clients in one storage slot, with fresh module registries.

Keep one module after dropping the second client. Its actual weak registry
field remains an expired handle while the third client is live. The process,
subscription counter, clock input and allocation arena are continuous.
"""

from argparse import ArgumentParser
from pathlib import Path

from game_client_oracle import ClientRuntime
from itch_reference import require
from linux_oracle import LinuxOracle
from module_registry_history import q
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom, REPLAY_ENDPOINT
from player_machine import Machine
from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP


class ControlledPlayer(PlayerRoom):
    """Use the host emulation only. Invoke the original constructor manually."""

    def __init__(self, path):
        Machine.__init__(self, path)
        self.seed = 12345


def play(path=None):
    if path:
        m = ControlledPlayer(path)
        new = m.pick(PLAYER_CLIENT_CTOR)
        drop = m.pick(
            (
                "::drop_glue::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>",
                "::drop_in_place::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>",
            )
        )
        clock_lookup = m.pick(
            "::GraphwarModuleContainer>::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>"
        )
        state_lookup = m.pick(
            "::GraphwarModuleContainer>::get_module_wk::<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>"
        )
        ident = m.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")
    else:
        m = ClientRuntime(12345, None, False)
        new, drop, clock_lookup, state_lookup, ident = (
            0x517690,
            0x5215A0,
            0x46D040,
            0x46C7C0,
            0x9C10C0,
        )
    client = m.alloc(72)
    old = []
    survivor = None
    for i, hold in enumerate([False, True, False]):
        a = m.alloc(32)
        m.wr(a, REPLAY_ENDPOINT)
        m.invoke(new, client, a, 0, 0, 0)
        c = m.rq(client + 64)
        queue = m.rq(client)
        require(
            [m.rq(c + j) for j in (0, 8, 16, 48)] == [1, 20, 0, 22], "registry layout"
        )
        require(m.rq(queue) == 24 and m.u32(ident) == 70 + i * 69, "new client")
        # Hold one synthetic Weak per client, across its final release.
        weak = m.alloc(8)
        m.wr(weak, q(c))
        m.wr(c + 8, q(m.rq(c + 8) + 1))
        for handle in old:
            require(
                not m.invoke(clock_lookup, handle),
                "old weak resolved after new constructor",
            )
        clock = m.invoke(clock_lookup, weak)
        require(clock and m.rq(clock) == 2, "clock lookup")
        # Discard the returned temporary clone, never the manager itself.
        m.wr(clock, q(1))
        state = m.invoke(state_lookup, weak)
        require(state and m.rq(state) == 2, "state lookup")
        if not hold:
            m.wr(state, q(1))
        links = [m.rq(state + 24 + j) for j in (208, 216, 224)]
        require(
            links == [state, queue, c],
            ("state manager links", links, [state, queue, c]),
        )
        if hold:
            survivor = state + 24 + 224
        if i == 2:
            require(m.rq(survivor) != c, "registry storage reuse")
            require(
                not m.invoke(clock_lookup, survivor),
                "surviving module found next clock",
            )
        rows = {m.rq(b + 16) for b in LinuxOracle.buckets(m, c + 24, 32)}
        require(len(rows) == 22 and {clock, state} <= rows, "initial managers")
        log = []

        def hook(u, op, a, n, v, _):
            if a == c or a == queue or a == c + 8 or a in rows:
                require(n == 8, "counter width")
                log.append((u.reg_read(IP), a, v))

        handle = m.uc.hook_add(UC_HOOK_MEM_WRITE, hook)
        m.uc.ctl_flush_tb()
        m.invoke(drop, client)
        m.uc.hook_del(handle)
        owner = [(pc, v) for pc, a, v in log if a == c]
        require(
            len(owner) == 1 and owner[0][1] == 0 and m.rq(c) == 0,
            "registry final owner",
        )
        require(m.rq(c + 8) == 1 + hold, "remaining registry weak")
        require(
            [v for pc, a, v in log if a == queue] == list(range(23, int(hold) - 1, -1)),
            "queue releases",
        )
        require(
            log[0][1:] == (queue, 23) and log[-1][1:] == (c + 8, 1 + hold),
            "first and last release",
        )
        final = {a: v for pc, a, v in log if a in rows}
        require(
            set(final) == rows
            and all(v == int(hold and a == state) for a, v in final.items()),
            "module lifetime",
        )
        oi = next(j for j, (_, a, _) in enumerate(log) if a == c)
        require(not any(a in rows for _, a, _ in log[:oi]), "manager before registry")
        require(not m.invoke(clock_lookup, weak), "lookup after registry release")
        if hold:
            require(
                m.rq(state) == 1
                and m.rq(queue) == 1
                and not m.invoke(clock_lookup, survivor),
                "survivor",
            )
        print(
            "client",
            i + 1,
            "counter",
            m.u32(ident),
            "registry release",
            hex(owner[0][0]),
            "last managers",
            sum(v == 0 for v in final.values()),
            "queue retained",
            int(hold),
        )
        old.append(weak)


if __name__ == "__main__":
    require(__debug__, "run without -O")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append")
    args = parser.parse_args()
    play()
    for path in args.player or []:
        play(path)
    if not args.player:
        print("Player cases NOT RUN")
