"""Check the sampled boundaries of the live campaign probe with a real ELF.

Only perturb the observer's client state or packet buffer. No library or
saved file is changed. A failure elsewhere does not count as a rejection.
"""

import argparse
import gc
from pathlib import Path
from unittest.mock import patch

import campaign_roundtrip as campaign
from campaign_transport import Candidate, FD
from linux_oracle import REF_DIR, emu
from player_machine import player_elf_machines


def controls(player):
    case = campaign.Case(75, (campaign.HIT,))
    reference = campaign.game(None, case)
    campaign.compare(case, campaign.game(player, case), reference)
    gc.collect()
    submit, step, invoke = campaign.submit, Candidate.step_wire, Candidate.invoke
    extra = b"\0\x02{}"

    def change_state(m, path, text):
        submit(m, path, text)
        assert m.u32(m.tick + 64) == 2 and m.rd(m.gsm + 288, 1) == b"\2"
        m.wr(m.gsm + 288, b"\3")
        m.restore_state = True

    def restore(m, data, local):
        if getattr(m, "restore_state", False):
            m.wr(m.gsm + 288, b"\2")
            m.restore_state = False
        return step(m, data, local)

    def early_send(m, address, *args):
        result = invoke(m, address, *args)
        if address == getattr(m, "next_tick", None) and m.u32(m.tick + 64) == 100:
            assert not m.writes
            m.writes[FD] = extra
        return result

    def reject(reason):
        try:
            campaign.game(player, case)
        except AssertionError as error:
            if error.args != (reason,):
                raise
            print("rejected", *reason)
        else:
            raise AssertionError(("missed mutation", reason))

    with (
        patch.object(campaign, "submit", change_state),
        patch.object(Candidate, "step_wire", restore),
    ):
        reject(("client state after dispatch", (2, 3), (2, 2)))
    gc.collect()
    with patch.object(Candidate, "invoke", early_send):
        reject(("uplink", 101, extra))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    assert set(player_elf_machines([args.player]).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    controls(args.player)


if __name__ == "__main__":
    main()
