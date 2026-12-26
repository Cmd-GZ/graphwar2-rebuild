"""Probe-only mutations applied to saved observations, not the game or inputs."""

import argparse
from copy import copy
from pathlib import Path

from result_authority import (
    check,
    check_batch,
    check_strokes,
    check_uplink,
    frames,
    get,
    CRATER,
)
from result_authority_player import BuiltWatch, Link, compare

observed = []
uplinks = []
rejected = []
original = BuiltWatch.verify
original_pump = Link.pump


def record_pump(self, packets, local):
    state = original_pump(self, packets, local)
    if self.ref.u32(self.ref.tick + 64) == 8:
        uplinks.append(self.uplink[0])
    return state


def record(self, ref, due, trace):
    summary = original(self, ref, due, trace)
    observed.append((self, ref, due))
    return summary


def reject(label, test):
    try:
        test()
    except AssertionError:
        print("rejected", label)
        rejected.append(label)
    else:
        raise RuntimeError("mutation not detected: " + label)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O")
    BuiltWatch.verify = record
    Link.pump = record_pump
    try:
        packets, masks = compare(
            args.player, "control", (77, 12345), False, 78901, False
        )
    finally:
        BuiltWatch.verify = original
        Link.pump = original_pump
    (server, reference, due), (host, h_ref, _), (guest, guest_ref, _) = observed
    check(due == 86 and len(host.events[41]) == 2 and len(guest.events[41]) == 1)
    check(get(frames(packets[2]), CRATER))
    check(len(uplinks) == 2 and uplinks[0] == uplinks[1])
    ack = uplinks[0]
    check_uplink(ack, 8)
    reject("extra upstream 38", lambda: check_uplink(ack * 2, 8))
    reject("missing upstream 38", lambda: check_uplink(b"", 8))
    reject("wrong-tick upstream 38", lambda: check_uplink(ack, 9))
    reject("downstream 38", lambda: check_batch(ack, 9, 11, 88))
    reject("upstream 41", lambda: check_uplink(packets[2], due))
    check_batch(packets[2], due, 9, due)
    reject("extra downstream 41", lambda: check_batch(packets[2] * 2, due, 9, due))
    reject("missing downstream 41", lambda: check_batch(b"", due, 9, due))
    local = copy(server)
    local.confirmations = list(server.confirmations)
    # Preserve both tick-end snapshots, ACK IDs and arrival times.
    tick, cid, stage, waiting, game = local.confirmations[2]
    check(waiting == [cid] and stage == "enter")
    local.confirmations[2] = (tick, cid, stage, [], game)
    reject("empty before second 38", lambda: original(local, reference, due, False))
    local = copy(reference)
    local.confirmations = list(reference.confirmations)
    local.confirmations[1] = (*local.confirmations[1][:3], [89, 90], 4)
    reject("unconsumed first 38", lambda: local.verify(9, due))
    local = copy(server)
    local.confirmations = list(server.confirmations)
    local.confirmations[4] = (*local.confirmations[4][:4], 4)
    reject(
        "stale state on execute return", lambda: original(local, reference, due, False)
    )
    local = copy(server)
    local.queued = [event for event in server.queued if event[1] != 38]
    reject("lost server 38 enqueue", lambda: original(local, reference, due, False))
    local = copy(guest)
    local.calls = guest.calls + [
        next(row for row in server.calls if row[1] == "execute")
    ]
    reject("client executes results", lambda: original(local, guest_ref, due, False))
    local = copy(host)
    local.calls = host.calls[:-1]
    reject("omitted second dig", lambda: original(local, h_ref, due, False))
    # Alter one bit only between strokes. The masks at frame ends stay untouched.
    for i, label in [(1, "first ret"), (2, "second entry")]:
        local = copy(host)
        local.strokes = list(host.strokes)
        raw = bytearray(local.strokes[i])
        raw[555476] ^= 1
        local.strokes[i] = bytes(raw)
        reject(label + " paired room", lambda: original(local, h_ref, due, False))
        reject(label + " stroke chain", lambda: check_strokes(local, *masks))
    print(len(rejected), "observation mutation checks passed")


if __name__ == "__main__":
    main()
