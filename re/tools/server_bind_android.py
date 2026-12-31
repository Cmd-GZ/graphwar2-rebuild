"""Stop the Android room workers at the port send, before the first tick.

Input is the default address, not an explicit zero. Keep the old scheduling
matrix separate. Its compiler-specific stack offsets are not used here.
"""

from argparse import ArgumentParser
from pathlib import Path
import gc

from pending_server import Host
from player_machine import player_elf_machines
from linux_oracle import _require as check

OFFSETS = {
    "arm96": {"baseline": 0x38, "candidate": 0x40},
    "arm99": {"baseline": 0x48, "candidate": 0x60},
}


class Ready(Exception):
    pass


class Setup(Host):
    def __init__(self, path):
        self.image = path
        super().__init__(path, "simultaneous", "A")

    def handler_offset(self, split):
        profile = self.image.parent.name
        check(split is None and self.port_high == (profile == "arm96"), "port ABI")
        return OFFSETS[profile][self.image.stem]

    def installed(self):
        super().installed()
        check(self.tick_count == 0, "premature tick")
        raise Ready

    def registration(self):
        try:
            self.play()
        except Ready:
            return tuple(self.registrations)
        raise AssertionError("worker missed the publication point")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--players", type=Path, required=True)
    args = parser.parse_args()
    check(__debug__, "run without -O")
    paths = [args.players / p / f"{v}.so" for p in OFFSETS for v in OFFSETS[p]]
    check(set(player_elf_machines(paths).values()) == {183}, "Android ABI")
    names = Setup(None).registration()
    for path in paths:
        player = Setup(path)
        check(player.registration() == names, "registration order")
        print(
            path.parent.name, path.stem, hex(player.bind), len(names), "subscriptions"
        )
        del player
        gc.collect()


if __name__ == "__main__":
    main()
