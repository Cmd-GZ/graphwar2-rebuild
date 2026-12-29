#!/usr/bin/env python3
"""Check that malformed token vectors fail even when the valid tokens are unchanged.

Change only the guest header observed at a single probe, then restore it. Run
the unmodified worker first so a broken baseline cannot count as rejection.
"""

import argparse
import gc
from unittest.mock import patch

import bot_diff_initial as diff
import bot_fine_scope as fine
from bot_worker_entropy import DX, SI, check


def trial(case, field, off, new):
    if case == "one":
        cls = fine.Original

        def run():
            return fine.trial(None, fine.Case("one", 0, 2, slots=1, per=1))
    else:
        cls = diff.Original

        def run():
            return diff.trial(
                None, next(c for c in diff.cases() if c.name == case), False
            )

    run()
    gc.collect()
    seen = []
    callback = getattr(cls, field)

    def modified(self, uc, pc):
        if seen:
            return callback(self, uc, pc)
        if field == "send_result":
            pos = self.rq(uc.reg_read(DX) + 8)
        elif field == "score":
            pos = uc.reg_read(DX)
        else:
            pos = uc.reg_read(SI)
        old = self.rq(pos + off)
        if case != "one":
            check(
                (self.rq(pos), self.rq(pos + 8), self.rq(pos + 16)) == (0, 8, 0),
                "expected real empty vector",
            )
        check(old != new, "no change")
        self.wq(pos + off, new)
        seen.append(old)
        try:
            return callback(self, uc, pc)
        finally:
            self.wq(pos + off, old)

    with patch.object(cls, field, modified):
        try:
            run()
        except AssertionError as exc:
            check(exc.args and exc.args[0] == "invalid token storage", str(exc))
        else:
            raise AssertionError(f"{case} {field} accepted a corrupt token header")
    check(len(seen) == 1, (field, seen))
    print(case, field, off, hex(seen[0]), "->", hex(new), "rejected")
    gc.collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    for case, field, off, val in [
        ("empty", "send_result", 0, 1 << 63),
        ("empty", "send_result", 8, 0),
        ("empty", "simplify", 0, 1 << 63),
        ("empty_search", "score", 0, 1 << 63),
        ("empty_search", "score", 8, 0),
        ("one", "send_result", 0, 0),
    ]:
        trial(case, field, off, val)
