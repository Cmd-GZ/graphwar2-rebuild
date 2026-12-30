"""Reproduce erasure and reject shutdown-specific corruptions, without touching any guest file."""
from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch
from bot_worker_shutdown import Active, Symbols, Original, check_player, HIGH
from legacy_bot_controls import reject
from legacy_bot_sites import LegacySymbols, resolve_bot
from bot_search_inputs import REF_CLOCK
from bot_worker_retire import REG


def controls(path):
    base = Symbols(path)
    with reject("unresolved worker", "worker backtrace entry"):
        base.launcher()
    sym = resolve_bot(base, REF_CLOCK, False)
    assert isinstance(sym, LegacySymbols)
    if sym.clock_site is not None:
        assert sym.clock_site == sym.callees[REF_CLOCK] and sym.closing_site is None
        field = "clock_site"
    else:
        assert REF_CLOCK not in sym.callees and sym.closing_site is not None
        field = "closing_site"
    print(
        "worker/send/join",
        field,
        *(
            hex(pc)
            for pc in (sym.launch.thread, sym.send.entry, sym.join, getattr(sym, field))
        ),
    )
    assert sym.send.vec_niche == HIGH
    one = Original().run_probe("Linux", 101, 0, 1)
    check_player(sym, 0, 2, one)
    with patch.object(sym, "registry_prefix", REG):
        with reject("wrong Registry spellings", "ambiguous or missing symbol"):
            check_player(sym, 0, 2, one)
    with patch.object(sym.send, "vec_niche", (1 << 64) - 1):
        with reject("1.99 Vec niche", "bot sender result"):
            check_player(sym, 0, 2, one)
    # Erase the resolved timer. The worker still has a valid answer and a
    # joined handle, so failure must be specific to the missing clock trace.
    with patch.object(sym, field, None):
        real = Active.run_probe
        rows = []
        def inspect(self, *args):
            row = real(self, *args)
            rows.append(row)
            return row
        with patch.object(Active, "run_probe", inspect):
            try:
                check_player(sym, 0, 2, one)
            except AssertionError:
                [row] = rows
                assert row["detail_sha256"] == one["detail_sha256"] and row["posted"] == one["posted"]
                assert (row["scores"], row["words"], row["result"]) == (53, 794, "Ok")
                assert not row["clock_returns"] and row["closing_checks"] is None
                print("rejected erased clock despite identical send")
            else:
                raise AssertionError("accepted missing clock")
    print("PASS 4 rejected controls")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    if not __debug__:
        parser.error("requires assertions")
    controls(parser.parse_args().player)
