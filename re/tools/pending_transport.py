"""Check pending-fire publication in clean ARM player builds on both sides of C-46.

Build the two directories with player_transport_build.sh. Keep this comparison
separate from the compiler scheduling matrices and their older frame layouts.
"""

import argparse
import gc
from pathlib import Path
import unittest

from unicorn import UC_HOOK_CODE
from pending_server import HIGH, LR, MUT, Host
from pending_state_history import check_producer
from player_machine import player_elf_machines
from player_transport_names import HANDLER, SERVER_HANDLER, client_type, legacy_listener
from itch_reference import require


class TransportRoom(Host):
    def __init__(self, path, mode, profile, stage):
        self.slot = 0x38 if (profile, stage) == ("arm96", "baseline") else 0x60
        old = profile == "arm96"
        super().__init__(path, mode, "C-1.96" if old else "C-1.99")
        require(self.port_high == old, "room build")
        require(
            (client_type(self.names, legacy=old) == HANDLER) == (stage == "candidate"),
            "wrong client stage",
        )
        listener = legacy_listener(self.names)
        expected = SERVER_HANDLER + ("<L>" if stage == "baseline" else "")
        require(listener == (expected if old else None), "wrong listener stage")

        self.observe_inline = old and stage == "candidate"
        self.observed = []
        if self.observe_inline:
            # Six calls in the remote handler use the event-sized deque helper.
            # Its name alone also matches another monomorphization.
            edges = self.legacy_edges(
                self.remote_site,
                "alloc::collections::vec_deque::VecDeque<T,A>::push_back_mut",
            )
            self.sites = {site for site, _ in edges}
            targets = {target for _, target in edges}
            require(
                len(edges) == len(self.sites) == 6 and len(targets) == 1, "deque calls"
            )
            (self.deque,) = targets
            self.uc.hook_add(
                UC_HOOK_CODE, self.pushed, begin=self.deque, end=self.deque
            )

    def pushed(self, u, pc, size, _):
        if not hasattr(self, "queue") or self.x(0) != self.queue + 24:
            return
        tag = self.rq(self.x(1)) - HIGH
        conn = self.u32(self.x(1) + 8)
        tick = self.tick_count
        site = u.reg_read(LR) - 4
        require(
            self.calls[-1] == (tick, conn, 4) and tick == 1 and tag == 5,
            "new connection",
        )
        require(
            self.rq(self.queue + 16) == MUT and self.rd(self.queue + 80, 1) == bytes(1),
            "direct FIFO borrow",
        )
        require(
            self.rq(self.queue + 48) == len(self.observed), "FIFO length before push"
        )
        self.observed.append((site, conn, len(self.tags)))
        # Preserve the arrival order. Host.finish separately reads the released queue.
        self.tags.append(tag)

    def check_sites(self, records):
        sites = {site for site, _, _ in records}
        require(len(sites) == 1 and sites <= self.sites, "direct publication site")

    def finish(self):
        if self.observe_inline:
            self.check_sites(self.observed)
            require(
                [(conn, i) for _, conn, i in self.observed] == [(89, 2), (90, 3)],
                "direct publications",
            )
            print("observed connection publications", self.observed)
        return super().finish()

    def handler_offset(self, split):
        return self.slot


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    for profile in ("arm96", "arm99"):
        cli.add_argument("--" + profile, type=Path, required=True)
    args = cli.parse_args()
    require(__debug__, "run with assertions enabled")
    paths = {
        (profile, stage): getattr(args, profile) / (stage + ".so")
        for profile in ("arm96", "arm99")
        for stage in ("baseline", "candidate")
    }
    require(
        set(player_elf_machines(paths.values()).values()) == {183},
        "expected Android ARM64",
    )
    for (profile, _), path in paths.items():
        check_producer(profile, path.read_bytes())

    for mode in ("simultaneous", "sequential", "timeout"):
        expected = Host(None, mode, "A").play()
        for (profile, stage), path in paths.items():
            room = TransportRoom(path, mode, profile, stage)
            actual = room.play()
            require(
                actual == expected,
                ("two streams, queue or requests", mode, profile, stage),
            )
            if args.negative and room.observe_inline:
                case = unittest.TestCase()
                with case.assertRaisesRegex(ValueError, "direct publication site"):
                    room.check_sites([(0, conn, i) for _, conn, i in room.observed])
                first, second = room.observed
                other = min(room.sites - {first[0]})
                with case.assertRaisesRegex(ValueError, "direct publication site"):
                    room.check_sites([first, (other, *second[1:])])
                print(
                    mode, "rejected common out-of-handler and split publication sites"
                )
            print(mode, profile, stage, "two streams, queue and requests match")
            del room
            gc.collect()
    if args.negative:
        case = unittest.TestCase()
        for (profile, stage), path in paths.items():
            room = TransportRoom(path, "simultaneous", profile, stage)
            room.slot += 8
            with case.assertRaisesRegex(AssertionError, "handler stack slot"):
                room.play()
            del room
            room = TransportRoom(path, "simultaneous", profile, stage)
            room.order = "C-1.99" if profile == "arm96" else "C-1.96"
            with case.assertRaisesRegex(AssertionError, "unexpected publication span"):
                room.play()
            del room
            gc.collect()
        print("Rejected changed handler locations and exchanged instruction sequences")


if __name__ == "__main__":
    main()
